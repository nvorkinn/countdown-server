"""NRK's client (broker/clients/nrk.py) against `responses`: radio.nrk.no's web login, renewal and the psapi calls.

What NRK answers here is made up in the shapes nrk-psapi reads (the login) and psapi.nrk.no answers (the catalogue).
"""

import hashlib
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from broker.clients import nrk

if TYPE_CHECKING:
    import requests

AUTHORIZE = "https://innlogging.nrk.no/connect/authorize?client_id=radio.nrk.no.web&state=s1&code_challenge=c1"
RECIPE = {"algorithm": "cscrypt:4:8:1:32", "salt": "salt-1"}
TOKEN_ANSWER = {
    "state": "LoggedIn",
    "session": {
        "user": {"sub": "nrk-sub-1", "name": "Someone"},
        "accessToken": "access-1",
        "serverEpochExpiry": 1_800_000_000,
        "expiresIn": 3600,
    },
}


def _json(request: requests.PreparedRequest) -> Any:
    body = request.body
    assert isinstance(body, str | bytes)
    return json.loads(body)


def _query(request: requests.PreparedRequest) -> dict[str, list[str]]:
    assert request.url is not None
    return parse_qs(urlsplit(request.url).query)


def _cookie(request: requests.PreparedRequest) -> str:
    cookie = request.headers["Cookie"]
    assert isinstance(cookie, str)
    return cookie


def _token_endpoints(cookie="cookie-2"):
    responses.post("https://radio.nrk.no/auth/csrf_init", json={})
    responses.get("https://radio.nrk.no/auth/contextinfo", json={"clientId": "radio.nrk.no.web"})
    responses.post(
        "https://radio.nrk.no/auth/session/tokenforsub/_",
        json=TOKEN_ANSWER,
        headers={"Set-Cookie": f"nrk.login={cookie}; Domain=radio.nrk.no; Path=/; Secure; HttpOnly"},
    )


def _login_endpoints(login_status=200):
    responses.get("https://radio.nrk.no/auth/web/login", status=302, headers={"Location": AUTHORIZE})
    responses.get(
        "https://innlogging.nrk.no/connect/authorize",
        status=302,
        headers={"Location": "https://innlogging.nrk.no/logginn?ReturnUrl=%2Fconnect%2Fauthorize%2Fcallback"},
    )
    responses.get("https://innlogging.nrk.no/logginn", body="<html>login</html>")
    responses.post("https://innlogging.nrk.no/getHashingInstructions", json={"current": RECIPE, "next": None})
    responses.post("https://innlogging.nrk.no/logginn", json={"ok": True}, status=login_status)
    responses.get(
        "https://innlogging.nrk.no/connect/authorize/callback",
        status=302,
        headers={"Location": "https://radio.nrk.no/auth/signin-oidc"},
    )
    responses.get(
        "https://radio.nrk.no/auth/signin-oidc",
        headers={"Set-Cookie": "nrk.login=cookie-1; Domain=radio.nrk.no; Path=/; Secure; HttpOnly"},
    )


def test_the_hash_is_scrypt_of_the_recipe():
    expected = hashlib.scrypt(b"hunter2", salt=b"salt-1", n=16, r=8, p=1, dklen=32).hex()
    assert nrk.hash_password("hunter2", RECIPE) == expected


def test_a_recipe_that_isnt_cscrypt_is_refused():
    with pytest.raises(nrk.NrkError):
        nrk.hash_password("hunter2", {"algorithm": "cleartext", "salt": None})


@responses.activate
def test_sign_in_goes_the_way_radio_nrk_nos_login_does():
    _login_endpoints()
    _token_endpoints()

    session = nrk.sign_in("someone@example.com", "hunter2")

    assert session == nrk.Session(
        cookie="cookie-2", access_token="access-1", expires_at=1_800_000_000, user_id="nrk-sub-1"
    )
    calls = {(call.request.method, urlsplit(call.request.url).path): call.request for call in responses.calls}
    login = calls["POST", "/logginn"]
    body = _json(login)
    assert body["username"] == "someone@example.com"
    assert body["clientId"] == "radio.nrk.no.web"
    assert body["hashedPassword"]["current"] == {"recipe": RECIPE, "hash": nrk.hash_password("hunter2", RECIPE)}
    # The exit URL already encoded, as the login page sends it.
    assert _query(login) == {"encodedExitUrl": ["https%3A%2F%2Fradio.nrk.no%2Fmittinnhold"]}
    # The callback takes the authorize request's query, the last redirect before the login page.
    callback = calls["GET", "/connect/authorize/callback"]
    assert _query(callback) == {
        "client_id": ["radio.nrk.no.web"],
        "state": ["s1"],
        "code_challenge": ["c1"],
    }
    # And the token is asked for with the session's cookie.
    assert "nrk.login=cookie-1" in _cookie(calls["POST", "/auth/session/tokenforsub/_"])
    assert all("User-Agent" in call.request.headers for call in responses.calls)


@responses.activate
def test_a_refused_password_is_refused():
    _login_endpoints(login_status=400)

    with pytest.raises(nrk.SignInRefusedError) as raised:
        nrk.sign_in("someone@example.com", "wrong-password")

    assert "wrong-password" not in str(raised.value)
    assert "someone@example.com" not in str(raised.value)


@responses.activate
def test_renew_swaps_the_cookie_for_a_token():
    _token_endpoints(cookie="cookie-3")

    session = nrk.renew("cookie-1")

    assert (session.access_token, session.cookie, session.user_id) == ("access-1", "cookie-3", "nrk-sub-1")
    assert "nrk.login=cookie-1" in _cookie(responses.calls[0].request)


@responses.activate
def test_a_session_nrk_signed_out_is_refused():
    responses.post("https://radio.nrk.no/auth/csrf_init", json={})
    responses.get("https://radio.nrk.no/auth/contextinfo", json={})
    responses.post("https://radio.nrk.no/auth/session/tokenforsub/_", status=401)

    with pytest.raises(nrk.SessionRefusedError):
        nrk.renew("cookie-1")


@responses.activate
def test_a_logged_out_answer_is_refused():
    responses.post("https://radio.nrk.no/auth/csrf_init", json={})
    responses.get("https://radio.nrk.no/auth/contextinfo", json={})
    responses.post("https://radio.nrk.no/auth/session/tokenforsub/_", json={"state": "LoggedOut", "session": None})

    with pytest.raises(nrk.SessionRefusedError):
        nrk.renew("cookie-1")


@responses.activate
def test_nrk_down_is_an_error_that_names_no_secret():
    responses.post("https://radio.nrk.no/auth/csrf_init", status=503)

    with pytest.raises(nrk.NrkError) as raised:
        nrk.renew("secret-cookie")

    assert "secret-cookie" not in str(raised.value)


@responses.activate
def test_an_episodes_progress_is_asked_for_by_show_and_episode_with_the_token():
    url = "https://psapi.nrk.no/radio/userdata/nrk-sub-1/progress/podcastepisode/dagsnytt_atten%7Cl_1"
    responses.get(url, json={"progress": "finished"})

    assert nrk.episode_progress("access-1", "nrk-sub-1", "dagsnytt_atten", "l_1") == {"progress": "finished"}
    assert responses.calls[0].request.headers["Authorization"] == "Bearer access-1"


@responses.activate
def test_an_episode_not_started_has_no_progress():
    url = "https://psapi.nrk.no/radio/userdata/nrk-sub-1/progress/podcastepisode/dagsnytt_atten%7Cl_1"
    responses.get(url, status=404)

    assert nrk.episode_progress("access-1", "nrk-sub-1", "dagsnytt_atten", "l_1") is None


@responses.activate
def test_a_position_is_put_as_radio_nrk_no_puts_it():
    url = "https://psapi.nrk.no/radio/userdata/nrk-sub-1/progress/podcastepisode/dagsnytt_atten%7Cl_1"
    responses.put(url, status=204)

    nrk.put_progress("access-1", "nrk-sub-1", "dagsnytt_atten", "l_1", "PT17M37S")

    assert _json(responses.calls[0].request) == {"position": "PT17M37S", "startPlaybackPosition": "PT17M37S"}


@responses.activate
def test_a_refused_token_is_a_refused_session():
    responses.get("https://psapi.nrk.no/radio/userdata/nrk-sub-1/favourites", status=401)

    with pytest.raises(nrk.SessionRefusedError):
        nrk.favourites("access-1", "nrk-sub-1")


@responses.activate
def test_the_progresses_link_is_read_for_the_person():
    href = "/radio/userdata/{userId}/progress/podcast/dagsnytt_atten?contentIds=abc"
    responses.get("https://psapi.nrk.no/radio/userdata/nrk-sub-1/progress/podcast/dagsnytt_atten", json=[])

    assert nrk.progresses("access-1", "nrk-sub-1", href) == []
    assert urlsplit(responses.calls[0].request.url).query == "contentIds=abc"


def test_a_progresses_link_elsewhere_is_refused():
    with pytest.raises(nrk.NrkError):
        nrk.progresses("access-1", "nrk-sub-1", "https://elsewhere.example/steal")


@responses.activate
def test_a_missing_show_is_not_found():
    responses.get("https://psapi.nrk.no/radio/catalog/podcast/nope", status=404)

    with pytest.raises(nrk.NotFoundError):
        nrk.podcast("nope")
