"""A fake Matrix homeserver (Continuwuity, as the clips use it), as the requests.Session clients/matrix.py calls.

It goes in app.extensions["matrix_session"].

It keeps the users, rooms, messages, redactions and media the calls make, and checks each call as Continuwuity would:
the appservice's token, the user it asserts (in the namespace `@kiosk-.*`, or the bot), that user existing and in the
room it acts in. The bot's `!admin media delete-list` in the admin room deletes the files listed, if the bot is an
admin. `down` makes every call fail to connect; `failing` makes calls to the routes named (e.g. "send") answer 500.
"""

import io
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

import requests

AS_TOKEN = "as-token-for-tests"
SERVER = "vorkinn.org"
BOT = f"@clips-bot:{SERVER}"
ADMIN_ROOM = f"!admins:{SERVER}"
NAMESPACE = re.compile(rf"^@kiosk-.*:{re.escape(SERVER)}$")


@dataclass
class Event:
    room_id: str
    sender: str
    content: dict[str, Any]
    redacted: bool = False


@dataclass
class Room:
    creator: str
    members: set[str] = field(default_factory=set)
    invited: set[str] = field(default_factory=set)
    is_direct: bool = False
    encrypted: bool = False


class FakeHomeserver:
    """The calls the clips make, answered from what earlier calls made."""

    def __init__(self) -> None:
        self.users: set[str] = {BOT}
        self.displaynames: dict[str, str] = {}
        self.rooms: dict[str, Room] = {ADMIN_ROOM: Room(creator=f"@conduit:{SERVER}")}
        self.events: dict[str, Event] = {}
        self.media: dict[str, tuple[str, bytes, str]] = {}  # mxc -> (content type, bytes, uploader)
        self.admin_commands: list[str] = []
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.failing: set[str] = set()
        self._ids = 0

    def make_bot_admin(self) -> None:
        """Do what `!admin users make-user-admin @clips-bot:...` does: force-join the bot to the admin room."""
        self.rooms[ADMIN_ROOM].members.add(BOT)

    def _id(self, prefix: str) -> str:
        self._ids += 1
        return f"{prefix}{self._ids:04d}"

    # --- requests.Session ---------------------------------------------------------------------------

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        json: Any = None,
        data: bytes | None = None,
        timeout: Any = None,  # noqa: ARG002
        stream: bool = False,  # noqa: ARG002
    ) -> requests.Response:
        if self.down:
            msg = "connection refused"
            raise requests.ConnectionError(msg)
        params = params or {}
        headers = headers or {}
        path = urlsplit(url).path
        if headers.get("Authorization") != f"Bearer {AS_TOKEN}":
            return _answer(401, {"errcode": "M_UNKNOWN_TOKEN"})
        as_user = params.get("user_id", BOT)
        if not (NAMESPACE.match(as_user) or as_user == BOT):
            return _answer(403, {"errcode": "M_EXCLUSIVE"})
        for name, pattern, handler in self._routes():
            match = re.fullmatch(pattern, path)
            if match and method == name.split(" ")[0]:
                route = name.split(" ")[1]
                self.calls.append((route, as_user))
                if route in self.failing:
                    return _answer(500, {"errcode": "M_UNKNOWN"})
                if route != "register" and as_user not in self.users:
                    return _answer(403, {"errcode": "M_FORBIDDEN", "error": "no such user"})
                args = [unquote(group) for group in match.groups()]
                return handler(as_user, *args, params=params, headers=headers, body=json, data=data)
        return _answer(404, {"errcode": "M_UNRECOGNIZED"})

    def _routes(self) -> list[tuple[str, str, Any]]:
        return [
            ("POST register", r"/_matrix/client/v3/register", self._register),
            ("PUT displayname", r"/_matrix/client/v3/profile/([^/]+)/displayname", self._displayname),
            ("POST createRoom", r"/_matrix/client/v3/createRoom", self._create_room),
            ("POST join", r"/_matrix/client/v3/join/([^/]+)", self._join),
            ("POST upload", r"/_matrix/media/v3/upload", self._upload),
            ("GET download", r"/_matrix/client/v1/media/download/([^/]+)/([^/]+)", self._download),
            ("PUT send", r"/_matrix/client/v3/rooms/([^/]+)/send/m\.room\.message/([^/]+)", self._send),
            ("PUT redact", r"/_matrix/client/v3/rooms/([^/]+)/redact/([^/]+)/([^/]+)", self._redact),
            ("GET alias", r"/_matrix/client/v3/directory/room/([^/]+)", self._alias),
        ]

    # --- the routes ---------------------------------------------------------------------------------

    def _register(self, _as_user: str, *, body: dict, **_: Any) -> requests.Response:
        if body.get("type") != "m.login.application_service" or not body.get("inhibit_login"):
            return _answer(400, {"errcode": "M_APPSERVICE_LOGIN_UNSUPPORTED"})
        user_id = f"@{body['username']}:{SERVER}"
        if not NAMESPACE.match(user_id):
            return _answer(400, {"errcode": "M_EXCLUSIVE"})
        if user_id in self.users:
            return _answer(400, {"errcode": "M_USER_IN_USE"})
        self.users.add(user_id)
        return _answer(200, {"user_id": user_id})

    def _displayname(self, as_user: str, user_id: str, *, body: dict, **_: Any) -> requests.Response:
        if user_id != as_user:
            return _answer(403, {"errcode": "M_FORBIDDEN"})
        self.displaynames[user_id] = body["displayname"]
        return _answer(200, {})

    def _create_room(self, as_user: str, *, body: dict, **_: Any) -> requests.Response:
        room_id = self._id("!room")
        room = Room(creator=as_user, members={as_user}, is_direct=bool(body.get("is_direct")))
        room.encrypted = any(s.get("type") == "m.room.encryption" for s in body.get("initial_state", []))
        for invitee in body.get("invite", []):
            room.invited.add(invitee)
        self.rooms[room_id] = room
        return _answer(200, {"room_id": room_id})

    def _join(self, as_user: str, room_id: str, **_: Any) -> requests.Response:
        room = self.rooms.get(room_id)
        if room is None or as_user not in room.invited | room.members:
            return _answer(403, {"errcode": "M_FORBIDDEN"})
        room.invited.discard(as_user)
        room.members.add(as_user)
        return _answer(200, {"room_id": room_id})

    def _upload(self, as_user: str, *, headers: dict, data: bytes, **_: Any) -> requests.Response:
        mxc = f"mxc://{SERVER}/{self._id('media')}"
        self.media[mxc] = (headers["Content-Type"], data, as_user)
        return _answer(200, {"content_uri": mxc})

    def _download(self, _as_user: str, server: str, media_id: str, **_: Any) -> requests.Response:
        found = self.media.get(f"mxc://{server}/{media_id}")
        if found is None:
            return _answer(404, {"errcode": "M_NOT_FOUND"})
        content_type, data, _uploader = found
        return _answer(200, data, content_type=content_type)

    def _send(self, as_user: str, room_id: str, _txn: str, *, body: dict, **_: Any) -> requests.Response:
        room = self.rooms.get(room_id)
        if room is None or as_user not in room.members:
            return _answer(403, {"errcode": "M_FORBIDDEN"})
        event_id = self._id("$event")
        self.events[event_id] = Event(room_id, as_user, body)
        if room_id == ADMIN_ROOM:
            self._admin(body["body"])
        return _answer(200, {"event_id": event_id})

    def _admin(self, command: str) -> None:
        self.admin_commands.append(command)
        lines = command.splitlines()
        if lines[0] == "!admin media delete-list" and lines[1] == "```" and lines[-1] == "```":
            for mxc in lines[2:-1]:
                self.media.pop(mxc, None)

    def _redact(self, as_user: str, room_id: str, event_id: str, _txn: str, **_: Any) -> requests.Response:
        event = self.events.get(event_id)
        if event is None or event.room_id != room_id:
            return _answer(404, {"errcode": "M_NOT_FOUND"})
        if event.sender != as_user:
            return _answer(403, {"errcode": "M_FORBIDDEN"})
        event.redacted = True
        event.content = {}
        return _answer(200, {"event_id": self._id("$redaction")})

    def _alias(self, _as_user: str, alias: str, **_: Any) -> requests.Response:
        if alias != f"#admins:{SERVER}":
            return _answer(404, {"errcode": "M_NOT_FOUND"})
        return _answer(200, {"room_id": ADMIN_ROOM, "servers": [SERVER]})

    # --- what the tests look at ---------------------------------------------------------------------

    def messages(self, room_id: str | None = None) -> list[Event]:
        """Return the messages not redacted (in `room_id`, if given), oldest first, the admin room's left out."""
        return [
            event
            for event in self.events.values()
            if not event.redacted and event.room_id != ADMIN_ROOM and room_id in (None, event.room_id)
        ]


def _answer(status: int, body: Any, content_type: str = "application/json") -> requests.Response:
    response = requests.Response()
    response.status_code = status
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    response.raw = io.BytesIO(raw)
    response.headers["Content-Type"] = content_type
    response.headers["Content-Length"] = str(len(raw))
    return response
