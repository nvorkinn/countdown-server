"""Test clients/matrix.py: the appservice's calls, how it names the user it acts as, and how failures are told apart."""

from unittest.mock import Mock

import pytest
import requests

from broker.clients import matrix
from broker.clients.matrix import MatrixClient, MatrixError
from tests import fake_matrix
from tests.fake_matrix import ADMIN_ROOM, BOT, SERVER, FakeHomeserver

KIOSK = f"@kiosk-0a1b2c3d4e5f:{SERVER}"


@pytest.fixture
def server():
    return FakeHomeserver()


@pytest.fixture
def client(server):
    return MatrixClient("http://matrix/", fake_matrix.AS_TOKEN, SERVER, session=server)


def test_a_user_is_registered_once_with_no_device(client, server):
    assert client.register("kiosk-0a1b2c3d4e5f") is True
    assert client.register("kiosk-0a1b2c3d4e5f") is False  # M_USER_IN_USE: there already
    assert KIOSK in server.users


def test_every_call_sends_the_token_and_asserts_the_user(client, server):
    session = Mock(wraps=server)
    MatrixClient("http://matrix", fake_matrix.AS_TOKEN, SERVER, session=session).register("kiosk-0a1b2c3d4e5f")
    MatrixClient("http://matrix", fake_matrix.AS_TOKEN, SERVER, session=session).set_displayname(KIOSK, "Living room")

    register, displayname = session.request.call_args_list
    assert register.args == ("POST", "http://matrix/_matrix/client/v3/register")
    assert register.kwargs["headers"]["Authorization"] == f"Bearer {fake_matrix.AS_TOKEN}"
    assert "user_id" not in register.kwargs["params"]
    assert (
        displayname.args[1] == f"http://matrix/_matrix/client/v3/profile/%40kiosk-0a1b2c3d4e5f%3A{SERVER}/displayname"
    )
    assert displayname.kwargs["params"] == {"user_id": KIOSK}
    assert server.displaynames == {KIOSK: "Living room"}


def test_a_wrong_token_is_refused_and_the_error_says_nothing_of_it(server):
    client = MatrixClient("http://matrix", "wrong-token", SERVER, session=server)

    with pytest.raises(MatrixError) as raised:
        client.register("kiosk-0a1b2c3d4e5f")

    assert (raised.value.status, raised.value.errcode) == (401, "M_UNKNOWN_TOKEN")
    assert "wrong-token" not in str(raised.value)
    assert not raised.value.unreachable


def test_a_homeserver_that_cant_be_reached_is_unreachable(client, server):
    server.down = True

    with pytest.raises(MatrixError) as raised:
        client.register("kiosk-0a1b2c3d4e5f")

    assert raised.value.status is None
    assert raised.value.unreachable
    assert fake_matrix.AS_TOKEN not in str(raised.value)


def test_an_answer_that_isnt_json_is_an_error(client):
    response = requests.Response()
    response.status_code = 502
    response._content = b"<html>Bad gateway</html>"
    session = Mock(request=Mock(return_value=response))

    with pytest.raises(MatrixError) as raised:
        MatrixClient("http://matrix", "t", SERVER, session=session).join(KIOSK, "!room:vorkinn.org")

    assert raised.value.status == 502
    assert raised.value.unreachable
    assert "!room" not in str(raised.value)  # ids are left out of the message


def test_a_room_is_made_joined_and_used_as_its_users(client, server):
    other = f"@kiosk-1b2c3d4e5f60:{SERVER}"
    for user in ("kiosk-0a1b2c3d4e5f", "kiosk-1b2c3d4e5f60"):
        client.register(user)

    room_id = client.create_direct_room(KIOSK, other)
    client.join(other, room_id)
    mxc = client.upload(KIOSK, b"webm", "audio/webm", "clip.webm")
    event_id = client.send_message(KIOSK, room_id, {"msgtype": "m.audio", "body": "Voice message", "url": mxc})

    assert server.rooms[room_id].members == {KIOSK, other}
    assert server.events[event_id].content["url"] == mxc
    download = client.download(other, mxc)
    assert (download.content_type, b"".join(download.chunks)) == ("audio/webm", b"webm")
    download.close()

    client.redact(KIOSK, room_id, event_id)
    assert server.events[event_id].redacted
    with pytest.raises(MatrixError) as raised:
        client.redact(KIOSK, room_id, "$gone")
    assert raised.value.not_found


def test_media_is_deleted_by_the_bots_admin_command(client, server):
    server.make_bot_admin()
    client.register("kiosk-0a1b2c3d4e5f")
    mxcs = [client.upload(KIOSK, b"one", "audio/webm", "a.webm"), client.upload(KIOSK, b"two", "video/webm", "b.webm")]

    client.delete_media(mxcs)

    assert server.media == {}
    assert server.admin_commands == ["\n".join(["!admin media delete-list", "```", *mxcs, "```"])]
    assert server.events[next(iter(server.events))].sender == BOT
    assert server.events[next(iter(server.events))].room_id == ADMIN_ROOM


def test_media_cant_be_deleted_until_the_bot_is_an_admin(client, server):
    client.register("kiosk-0a1b2c3d4e5f")
    mxc = client.upload(KIOSK, b"one", "audio/webm", "a.webm")

    with pytest.raises(MatrixError):
        client.delete_media([mxc])

    assert mxc in server.media


def test_nothing_to_delete_sends_nothing(client, server):
    client.delete_media([])

    assert server.calls == []


@pytest.mark.parametrize("mxc", ["https://x/y", "mxc://", "mxc://server", "mxc://server/", "mxc://s/a/b"])
def test_only_an_mxc_uri_is_parsed(mxc):
    with pytest.raises(ValueError, match="mxc"):
        matrix.parse_mxc(mxc)


def test_an_mxc_uri_is_its_server_and_media_id():
    assert matrix.parse_mxc("mxc://vorkinn.org/AbC123") == ("vorkinn.org", "AbC123")
