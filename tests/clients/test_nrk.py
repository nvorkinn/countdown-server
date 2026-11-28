"""NRK's client (broker/clients/nrk.py) against `responses`: renewing radio.nrk.no's session, and the psapi calls.

What NRK answers here is made up in the shapes nrk-psapi reads (the session) and psapi.nrk.no answers (the catalogue).
"""

import json
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import pytest
import responses

from broker.clients import nrk

if TYPE_CHECKING:
    import requests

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


def _cookie(request: requests.PreparedRequest) -> str:
    cookie = request.headers["Cookie"]
    assert isinstance(cookie, str)
    return cookie


def _token_endpoints(cookie="session-2"):
    responses.post("https://radio.nrk.no/auth/csrf_init", json={})
    responses.get("https://radio.nrk.no/auth/contextinfo", json={"clientId": "radio.nrk.no.web"})
    responses.post(
        "https://radio.nrk.no/auth/session/tokenforsub/_",
        json=TOKEN_ANSWER,
        headers={"Set-Cookie": f"nrk.auth.v2={cookie}; Domain=radio.nrk.no; Path=/; Secure; HttpOnly"},
    )


@responses.activate
def test_renew_swaps_the_cookies_for_a_token_and_keeps_what_nrk_set():
    _token_endpoints(cookie="session-3")

    session = nrk.renew("Cookie: nrk.login=1; nrk.auth.v2=session-1; nrk.auth.h=h-1")

    assert (session.access_token, session.user_id) == ("access-1", "nrk-sub-1")
    assert session.cookie == "nrk.login=1; nrk.auth.v2=session-3; nrk.auth.h=h-1"
    assert _cookie(responses.calls[0].request) == "nrk.login=1; nrk.auth.v2=session-1; nrk.auth.h=h-1"


def test_no_cookies_are_refused_without_asking_nrk():
    with pytest.raises(nrk.SessionRefusedError):
        nrk.renew("just-a-value")


@pytest.mark.parametrize(
    ("header", "cookies"),
    [
        ("a=1; b=2", {"a": "1", "b": "2"}),
        ("Cookie: a=1;b=x=y;", {"a": "1", "b": "x=y"}),
        (" a = 1 ; empty= ; noequals", {"a": "1"}),
    ],
)
def test_a_cookie_header_is_read_by_name(header, cookies):
    assert nrk.parse_cookies(header) == cookies


@responses.activate
def test_a_session_nrk_signed_out_is_refused():
    responses.post("https://radio.nrk.no/auth/csrf_init", json={})
    responses.get("https://radio.nrk.no/auth/contextinfo", json={})
    responses.post("https://radio.nrk.no/auth/session/tokenforsub/_", status=401)

    with pytest.raises(nrk.SessionRefusedError):
        nrk.renew("nrk.auth.v2=session-1")


@responses.activate
def test_a_logged_out_answer_is_refused():
    responses.post("https://radio.nrk.no/auth/csrf_init", json={})
    responses.get("https://radio.nrk.no/auth/contextinfo", json={})
    responses.post("https://radio.nrk.no/auth/session/tokenforsub/_", json={"state": "LoggedOut", "session": None})

    with pytest.raises(nrk.SessionRefusedError):
        nrk.renew("nrk.auth.v2=session-1")


@responses.activate
def test_nrk_down_is_an_error_that_names_no_secret():
    responses.post("https://radio.nrk.no/auth/csrf_init", status=503)

    with pytest.raises(nrk.NrkError) as raised:
        nrk.renew("nrk.auth.v2=secret-cookie")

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
