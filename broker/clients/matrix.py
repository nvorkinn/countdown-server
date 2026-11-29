"""Talks to the Matrix homeserver (Continuwuity) as an application service, for the tablet clips (services/clips.py).

The broker holds the appservice's as_token and owns the exclusive user namespace `@kiosk-.*:<server name>`: every call
sends the token as `Authorization: Bearer <as_token>` and names the user it acts as with `?user_id=` (identity
assertion), so no kiosk has a password, device or access token of its own. Without `user_id` a call acts as the
registration's sender_localpart, the bot (`@clips-bot`).

Endpoints, checked against Continuwuity v26.9.4's source (src/api):
- POST /_matrix/client/v3/register {"type": "m.login.application_service", "username", "inhibit_login": true}:
  creates the user with no device (client/account/register.rs). It works with registration closed and in OIDC
  exclusive mode, where appservice *login* doesn't; an existing user is 400 M_USER_IN_USE.
- PUT /_matrix/client/v3/profile/{userId}/displayname {"displayname"}.
- POST /_matrix/client/v3/createRoom, POST /_matrix/client/v3/join/{roomId}: as any user the appservice owns.
- POST /_matrix/media/v3/upload?filename= (the body is the file; Continuwuity's max_request_size, 20 MiB by
  default, caps it) -> {"content_uri"}; GET /_matrix/client/v1/media/download/{serverName}/{mediaId}, the
  authenticated media (unauthenticated /_matrix/media/v3/download is off by default).
- PUT /_matrix/client/v3/rooms/{roomId}/send/m.room.message/{txnId} -> {"event_id"};
  PUT /_matrix/client/v3/rooms/{roomId}/redact/{eventId}/{txnId}.
- GET /_matrix/client/v3/directory/room/{roomAlias} -> {"room_id"}: the admin room is `#admins:<server name>`.

The token is a server secret: it is only ever sent to the homeserver, and never logged or put in an error message.
"""

import logging
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import requests

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

TIMEOUT = (3.05, 15)  # connect, read: a tablet waits on these
# An upload of up to 20 MiB on the same Docker network: generous, as the homeserver writes it to disk first.
UPLOAD_TIMEOUT = (3.05, 60)
# The download streams through to the tablet, CHUNK bytes at a time.
CHUNK = 64 * 1024


class MatrixError(Exception):
    """The homeserver couldn't be reached, or refused a call. The text is safe to log (it never has the token).

    `status` is the HTTP status (None when it couldn't be reached) and `errcode` Matrix's (M_FORBIDDEN, ...), if any.
    """

    def __init__(self, message: str, status: int | None = None, errcode: str | None = None) -> None:
        """Say what failed, and how the homeserver answered."""
        super().__init__(message)
        self.status = status
        self.errcode = errcode

    @property
    def unreachable(self) -> bool:
        """Whether the homeserver couldn't be reached or failed itself (5xx), rather than refusing the call."""
        return self.status is None or self.status >= 500  # noqa: PLR2004 -- HTTP's server errors

    @property
    def not_found(self) -> bool:
        """Whether the thing asked about doesn't exist (any longer)."""
        return self.status == 404 or self.errcode == "M_NOT_FOUND"  # noqa: PLR2004 -- HTTP's Not Found


@dataclass(frozen=True)
class Download:
    """A media file being streamed from the homeserver: its type, length if known, and bytes (iter once, then close)."""

    content_type: str
    content_length: str | None
    chunks: Iterator[bytes]
    close: Any


def txn_id() -> str:
    """Return a fresh transaction id, which makes a retried send or redaction happen once."""
    return secrets.token_hex(16)


def parse_mxc(mxc: str) -> tuple[str, str]:
    """Return an `mxc://<server>/<media id>` URI's server name and media id; ValueError if it isn't one."""
    server, _, media_id = mxc.removeprefix("mxc://").partition("/")
    if not mxc.startswith("mxc://") or not server or not media_id or "/" in media_id:
        msg = "not an mxc:// URI"
        raise ValueError(msg)
    return server, media_id


class MatrixClient:
    """The calls the clips make, as the appservice's users."""

    def __init__(self, base_url: str, as_token: str, server_name: str, session: requests.Session | None = None) -> None:
        """Talk to the homeserver at `base_url` (its client API) with the appservice's `as_token`."""
        self._base_url = base_url.rstrip("/")
        self._as_token = as_token
        self.server_name = server_name
        self._session = session or requests.Session()

    def user_id(self, localpart: str) -> str:
        """Return the full user id of a localpart on this server: `@<localpart>:<server name>`."""
        return f"@{localpart}:{self.server_name}"

    def _call(  # noqa: PLR0913 -- requests' own keywords, passed on
        self,
        method: str,
        path: str,
        *,
        as_user: str | None = None,
        params: dict[str, str] | None = None,
        timeout: tuple[float, float] = TIMEOUT,
        stream: bool = False,
        **kwargs: Any,  # noqa: ANN401 -- passed on to requests
    ) -> requests.Response:
        """Make a call (as `as_user`, a full user id, if given); return the response, or raise MatrixError."""
        query = dict(params or {})
        if as_user is not None:
            query["user_id"] = as_user
        try:
            response = self._session.request(
                method,
                f"{self._base_url}{path}",
                params=query,
                headers={"Authorization": f"Bearer {self._as_token}", **kwargs.pop("headers", {})},
                timeout=timeout,
                stream=stream,
                **kwargs,
            )
        except requests.RequestException as error:
            # The exception's type only: its text has the URL, which is safe, but nothing more is needed.
            msg = f"{method} {_route(path)}: couldn't reach the homeserver ({type(error).__name__})"
            raise MatrixError(msg) from error
        if response.ok:
            return response
        errcode = None
        try:
            body = response.json()
            errcode = body.get("errcode") if isinstance(body, dict) else None
        except ValueError:
            pass
        response.close()
        msg = f"{method} {_route(path)}: {response.status_code} {errcode or ''}".rstrip()
        raise MatrixError(msg, response.status_code, errcode)

    def _json(self, response: requests.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError as error:
            msg = "the homeserver answered something that isn't JSON"
            raise MatrixError(msg, response.status_code) from error
        if not isinstance(body, dict):
            msg = "the homeserver answered something that isn't a JSON object"
            raise MatrixError(msg, response.status_code)
        return body

    def register(self, localpart: str) -> bool:
        """Create the user `localpart` in the appservice's namespace, with no device; return False if it existed."""
        body = {"type": "m.login.application_service", "username": localpart, "inhibit_login": True}
        try:
            self._call("POST", "/_matrix/client/v3/register", json=body)
        except MatrixError as error:
            if error.errcode == "M_USER_IN_USE":
                return False
            raise
        return True

    def set_displayname(self, user_id: str, name: str) -> None:
        """Set the user's display name, which Matrix clients (Element) show for it."""
        self._call(
            "PUT",
            f"/_matrix/client/v3/profile/{quote(user_id, safe='')}/displayname",
            as_user=user_id,
            json={"displayname": name},
        )

    def create_direct_room(self, as_user: str, invitee: str) -> str:
        """Create an unencrypted private room between `as_user` and `invitee` (invited), and return its id.

        The private_chat preset: invite-only, history shared with members, no guests. No m.room.encryption, as the
        broker reads and writes the room in the clear.
        """
        body = {"preset": "private_chat", "is_direct": True, "invite": [invitee]}
        response = self._call("POST", "/_matrix/client/v3/createRoom", as_user=as_user, json=body)
        room_id = self._json(response).get("room_id")
        if not isinstance(room_id, str):
            msg = "createRoom answered no room_id"
            raise MatrixError(msg, response.status_code)
        return room_id

    def join(self, as_user: str, room_id: str) -> None:
        """Join `as_user` to a room it has been invited to."""
        self._call("POST", f"/_matrix/client/v3/join/{quote(room_id, safe='')}", as_user=as_user, json={})

    def upload(self, as_user: str, data: bytes, content_type: str, filename: str) -> str:
        """Upload a file as `as_user`, and return its mxc:// URI."""
        response = self._call(
            "POST",
            "/_matrix/media/v3/upload",
            as_user=as_user,
            params={"filename": filename},
            headers={"Content-Type": content_type},
            data=data,
            timeout=UPLOAD_TIMEOUT,
        )
        mxc = self._json(response).get("content_uri")
        if not isinstance(mxc, str):
            msg = "upload answered no content_uri"
            raise MatrixError(msg, response.status_code)
        return mxc

    def download(self, as_user: str, mxc: str) -> Download:
        """Start streaming a file the homeserver has, as `as_user`; the caller iterates its chunks, then closes it."""
        server, media_id = parse_mxc(mxc)
        response = self._call(
            "GET",
            f"/_matrix/client/v1/media/download/{quote(server, safe='')}/{quote(media_id, safe='')}",
            as_user=as_user,
            stream=True,
        )
        return Download(
            content_type=response.headers.get("Content-Type", "application/octet-stream"),
            content_length=response.headers.get("Content-Length"),
            chunks=response.iter_content(CHUNK),
            close=response.close,
        )

    def send_message(self, as_user: str | None, room_id: str, content: dict[str, Any]) -> str:
        """Send an m.room.message event as `as_user` (None: the bot); return its event id."""
        response = self._call(
            "PUT",
            f"/_matrix/client/v3/rooms/{quote(room_id, safe='')}/send/m.room.message/{txn_id()}",
            as_user=as_user,
            json=content,
        )
        event_id = self._json(response).get("event_id")
        if not isinstance(event_id, str):
            msg = "send answered no event_id"
            raise MatrixError(msg, response.status_code)
        return event_id

    def redact(self, as_user: str, room_id: str, event_id: str) -> None:
        """Redact an event of `as_user`'s: the homeserver strips its content (the media's URI with it)."""
        self._call(
            "PUT",
            f"/_matrix/client/v3/rooms/{quote(room_id, safe='')}/redact/{quote(event_id, safe='')}/{txn_id()}",
            as_user=as_user,
            json={"reason": "expired"},
        )

    def resolve_alias(self, alias: str) -> str:
        """Return the id of the room a local alias (`#admins:<server name>`) names."""
        response = self._call("GET", f"/_matrix/client/v3/directory/room/{quote(alias, safe='')}")
        room_id = self._json(response).get("room_id")
        if not isinstance(room_id, str):
            msg = "the alias lookup answered no room_id"
            raise MatrixError(msg, response.status_code)
        return room_id

    def delete_media(self, mxcs: list[str]) -> None:
        """Have the homeserver delete media files, by an admin command the bot sends to the admin room.

        No client API deletes media, so the bot (the registration's sender_localpart, which must have been made an
        admin: see the README's Tablet clips) sends `!admin media delete-list` with the URIs in a code block, one
        per line, into `#admins:<server name>`. Continuwuity runs it and answers in the room; it deletes each file
        it has, skipping (not failing on) any it doesn't, so sending the same URI again is harmless.
        """
        if not mxcs:
            return
        room_id = self.resolve_alias(f"#admins:{self.server_name}")
        body = "\n".join(["!admin media delete-list", "```", *mxcs, "```"])
        self.send_message(None, room_id, {"msgtype": "m.text", "body": body})


def _route(path: str) -> str:
    """Return a path with the ids in it left out, for an error message: the API route it is."""
    for prefix in (
        "/_matrix/client/v3/profile/",
        "/_matrix/client/v3/join/",
        "/_matrix/client/v3/rooms/",
        "/_matrix/client/v1/media/download/",
        "/_matrix/client/v3/directory/room/",
    ):
        if path.startswith(prefix):
            return f"{prefix}..."
    return path
