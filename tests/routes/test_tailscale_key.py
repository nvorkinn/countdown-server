"""POST /api/devices/tailscale/key: a paired touchscreen's auth key for the admin's tailnet, Tailscale faked."""

import logging

import pytest
import requests
from countdown_api import fixtures
from countdown_api.models import TailscaleKey

from broker.clients.tailscale import API, KEY_TTL_SECONDS
from broker.services.pair_throttle import TAILSCALE_KEYS_PER_HOUR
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
    """Stands in for the client's requests.Session: a token, then a key, or what `fail` says."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail: requests.RequestException | int | None = None

    def request(self, method: str, url: str, **kwargs: object) -> _Answer:
        assert method == "POST"
        self.calls.append((url.removeprefix(API), kwargs))
        if url.endswith("/oauth/token"):
            return _Answer(200, {"access_token": ACCESS_TOKEN})
        if isinstance(self.fail, requests.RequestException):
            raise self.fail
        if self.fail is not None:
            return _Answer(self.fail, {"message": f"refused {ACCESS_TOKEN}"})
        return _Answer(200, {"id": "k123", "key": KEY})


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
    assert (answer.key, answer.expires_in) == (KEY, KEY_TTL_SECONDS)
    path, asked = tailscale.calls[1]
    assert path == "/tailnet/-/keys"
    assert asked["json"]["description"] == f"kiosk {device_id}"
    assert asked["json"]["capabilities"]["devices"]["create"] == {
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

    create = tailscale.calls[1][1]["json"]["capabilities"]["devices"]["create"]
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


def test_a_touchscreen_that_keeps_asking_is_told_to_wait(app, client, tailscale):
    _paired(app, client)

    answers = [client.post(URL, headers=_auth()) for _ in range(TAILSCALE_KEYS_PER_HOUR + 1)]

    assert [answer.status_code for answer in answers] == [200] * TAILSCALE_KEYS_PER_HOUR + [429]
    assert int(answers[-1].headers["Retry-After"]) > 0
    assert len(tailscale.calls) == 2 * TAILSCALE_KEYS_PER_HOUR
