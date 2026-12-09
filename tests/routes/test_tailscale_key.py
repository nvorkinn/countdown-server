"""POST /api/devices/tailscale/key: a paired touchscreen's auth key for the admin's tailnet, Tailscale faked."""

import logging

import pytest
import requests
from countdown_api import fixtures
from countdown_api.models import TailscaleKey

from broker.clients.tailscale import API, KEY_TTL_SECONDS
from broker.services.tailscale_keys import LiveKeys
from tests.routes.test_touchscreens import SECRET, _auth, _paired, _registered

URL = "/api/devices/tailscale/key"
CLIENT_SECRET = "tskey-client-not-a-real-secret"
ACCESS_TOKEN = "tskey-api-not-a-real-token"
KEY = fixtures.load("touchscreen.json")["tailscale_key"]["key"]


class _Answer:
    def __init__(self, status: int, body: object) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> object:
        return self._body


class FakeTailscale:
    """Stands in for the client's requests.Session: a token, then keys made and revoked, or what `fail` says."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.fail: requests.RequestException | int | None = None
        self.fail_revoking = False
        self.live: list[str] = []
        self._made = 0

    def request(self, method: str, url: str, **kwargs: object) -> _Answer:
        path = url.removeprefix(API)
        self.calls.append((method, path, kwargs))
        if path == "/oauth/token":
            return _Answer(200, {"access_token": ACCESS_TOKEN})
        if method == "DELETE":
            if self.fail_revoking:
                return _Answer(500, {"message": f"refused {ACCESS_TOKEN}"})
            self.live.remove(path.removeprefix("/tailnet/-/keys/"))
            return _Answer(200, None)
        if isinstance(self.fail, requests.RequestException):
            raise self.fail
        if self.fail is not None:
            return _Answer(self.fail, {"message": f"refused {ACCESS_TOKEN}"})
        self._made += 1
        self.live.append(f"k{self._made}")
        return _Answer(200, {"id": f"k{self._made}", "key": f"{KEY}-{self._made}"})

    def made(self) -> list[dict]:
        """Return the bodies of the keys asked for."""
        return [kwargs["json"] for method, path, kwargs in self.calls if (method, path) == ("POST", "/tailnet/-/keys")]


@pytest.fixture
def tailscale(app):
    """Give the server a Tailscale OAuth client, with Tailscale itself faked."""
    fake = FakeTailscale()
    app.config["TAILSCALE_OAUTH_CLIENT_ID"] = "client-id"
    app.config["TAILSCALE_OAUTH_CLIENT_SECRET"] = CLIENT_SECRET
    app.extensions["tailscale_session"] = fake
    return fake


def test_a_paired_touchscreen_gets_a_key_that_is_never_kept(app, client, tailscale):
    device_id = _paired(app, client)

    response = client.post(URL, headers=_auth())

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    answer = TailscaleKey.model_validate(response.get_json())
    assert (answer.key, answer.expires_in) == (f"{KEY}-1", KEY_TTL_SECONDS)
    (asked,) = tailscale.made()
    assert asked["description"] == f"kiosk {device_id}"
    assert asked["capabilities"]["devices"]["create"] == {
        "reusable": False,
        "ephemeral": False,
        "preauthorized": False,
        "tags": ["tag:kiosk"],
    }


def test_the_server_can_be_set_to_approve_touchscreens_beforehand(app, client, tailscale):
    app.config["TAILSCALE_PREAUTHORIZED"] = True
    app.config["TAILSCALE_KIOSK_TAG"] = "tag:screens"
    _paired(app, client)

    assert client.post(URL, headers=_auth()).status_code == 200

    create = tailscale.made()[0]["capabilities"]["devices"]["create"]
    assert (create["preauthorized"], create["tags"]) == (True, ["tag:screens"])


def test_a_touchscreen_no_one_owns_gets_no_key(app, client, tailscale):
    _registered(app, client)

    response = client.post(URL, headers=_auth())

    assert response.status_code == 409
    assert tailscale.calls == []


def test_an_unknown_secret_gets_no_key(app, client, tailscale):
    _paired(app, client)

    assert client.post(URL).status_code == 401
    assert client.post(URL, headers=_auth("0" * len(SECRET))).status_code == 401
    assert tailscale.calls == []


def test_a_server_with_no_oauth_client_makes_no_keys(app, client):
    _paired(app, client)

    assert client.post(URL, headers=_auth()).status_code == 503


def test_a_page_is_never_answered_the_key(app, client, tailscale):
    origin = "https://app.example"
    app.config["TOUCHSCREEN_RETURN_ORIGINS"] = frozenset({origin})
    _paired(app, client)

    response = client.post(URL, headers=_auth() | {"Origin": origin})

    assert "Access-Control-Allow-Origin" not in response.headers
    # The app's other calls are answered.
    account = client.get("/api/devices/account", headers=_auth() | {"Origin": origin})
    assert "Access-Control-Allow-Origin" in account.headers


@pytest.mark.parametrize("failure", [403, requests.ConnectionError(f"could not send {ACCESS_TOKEN}")])
def test_a_key_tailscale_wont_make_is_a_502_that_logs_no_secret(app, client, tailscale, caplog, failure):
    _paired(app, client)
    tailscale.fail = failure

    with caplog.at_level(logging.INFO):
        response = client.post(URL, headers=_auth())

    assert response.status_code == 502
    assert response.get_json() == {"error": "Tailscale couldn't make the key"}
    assert ACCESS_TOKEN not in caplog.text
    assert CLIENT_SECRET not in caplog.text


def test_the_key_is_not_logged(app, client, tailscale, caplog):
    _paired(app, client)

    with caplog.at_level(logging.DEBUG):
        assert client.post(URL, headers=_auth()).status_code == 200

    assert KEY not in caplog.text


def test_a_new_key_takes_the_place_of_the_touchscreens_last_one(app, client, tailscale):
    _paired(app, client)

    answers = [client.post(URL, headers=_auth()) for _ in range(8)]

    # However often it asks, it is answered, and one key is left that works.
    assert [answer.status_code for answer in answers] == [200] * 8
    assert tailscale.live == ["k8"]
    assert answers[-1].get_json()["key"] == f"{KEY}-8"


def test_a_key_that_ran_out_is_not_revoked(app, client, tailscale):
    _paired(app, client)
    now = [0.0]
    app.extensions["tailscale_keys"] = LiveKeys(ttl=KEY_TTL_SECONDS, clock=lambda: now[0])

    assert client.post(URL, headers=_auth()).status_code == 200
    now[0] += KEY_TTL_SECONDS
    assert client.post(URL, headers=_auth()).status_code == 200

    assert [method for method, _, _ in tailscale.calls].count("DELETE") == 0


def test_a_last_key_that_wont_be_revoked_does_not_stop_the_new_one(app, client, tailscale, caplog):
    _paired(app, client)
    assert client.post(URL, headers=_auth()).status_code == 200
    tailscale.fail_revoking = True

    with caplog.at_level(logging.WARNING):
        response = client.post(URL, headers=_auth())

    assert response.status_code == 200
    assert "didn't revoke" in caplog.text
    assert ACCESS_TOKEN not in caplog.text


def test_a_key_tailscale_wont_make_leaves_the_touchscreen_with_none(app, client, tailscale):
    _paired(app, client)
    assert client.post(URL, headers=_auth()).status_code == 200
    tailscale.fail = 500

    assert client.post(URL, headers=_auth()).status_code == 502

    assert tailscale.live == []


def test_each_touchscreen_has_a_key_of_its_own():
    keys = LiveKeys(ttl=600)

    assert keys.remember("a", "k1") is None
    assert keys.remember("b", "k2") is None
    # A key made meanwhile for the same touchscreen is handed back, to be revoked.
    assert keys.remember("a", "k3") == "k1"
    assert keys.take("a") == "k3"
    assert keys.take("a") is None
    assert keys.take("b") == "k2"


class FakeTelegram:
    """Stands in for requests when the admin is told: records what is sent, or fails as `fail` says."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, object]] = []
        self.fail: requests.RequestException | int | None = None

    def request(self, method: str, url: str, **kwargs: object) -> _Answer:
        assert method == "POST"
        if isinstance(self.fail, requests.RequestException):
            raise self.fail
        self.sent.append((url, kwargs["json"]))
        return _Answer(self.fail or 200, {"ok": self.fail is None})


BOT_TOKEN = "123456:not-a-real-bot-token"


@pytest.fixture
def telegram(app):
    """Give the server a Telegram bot and the admin's chat, with Telegram itself faked."""
    fake = FakeTelegram()
    app.config["TELEGRAM_BOT_TOKEN"] = BOT_TOKEN
    app.config["TELEGRAM_ADMIN_CHAT_ID"] = "4242"
    app.extensions["telegram_session"] = fake
    return fake


def test_the_admin_is_told_which_touchscreen_is_joining_and_where_to_approve_it(app, client, tailscale, telegram):
    device_id = _paired(app, client)

    response = client.post(URL, headers=_auth())
    response.close()

    ((url, message),) = telegram.sent
    assert url == f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    assert message["chat_id"] == "4242"
    assert device_id in message["text"]
    assert "https://login.tailscale.com/admin/machines" in message["text"]
    # The key is the touchscreen's alone.
    assert response.get_json()["key"] not in message["text"]


def test_the_admin_is_told_a_touchscreen_approved_beforehand_needs_nothing(app, client, tailscale, telegram):
    app.config["TAILSCALE_PREAUTHORIZED"] = True
    _paired(app, client)

    client.post(URL, headers=_auth()).close()

    assert "approved already" in telegram.sent[0][1]["text"]
    assert "admin/machines" not in telegram.sent[0][1]["text"]


def test_no_one_is_told_of_a_key_that_was_not_made(app, client, tailscale, telegram):
    _registered(app, client)
    client.post(URL, headers=_auth()).close()
    tailscale.fail = 500

    assert telegram.sent == []


def test_a_server_with_no_bot_tells_no_one(app, client, tailscale):
    fake = FakeTelegram()
    app.extensions["telegram_session"] = fake
    _paired(app, client)

    response = client.post(URL, headers=_auth())
    response.close()

    assert response.status_code == 200
    assert fake.sent == []


@pytest.mark.parametrize("failure", [401, requests.ConnectionError(f"could not reach /bot{BOT_TOKEN}/sendMessage")])
def test_a_message_that_cant_be_sent_changes_nothing_and_logs_no_token(
    app, client, tailscale, telegram, caplog, failure
):
    _paired(app, client)
    telegram.fail = failure

    with caplog.at_level(logging.DEBUG):
        response = client.post(URL, headers=_auth())
        response.close()

    assert response.status_code == 200
    assert "didn't tell the admin" in caplog.text
    assert BOT_TOKEN not in caplog.text
