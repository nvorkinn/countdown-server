"""Test a touchscreen's NRK podcasts: its routes, its config's podcasts section, and linking NRK on the Account page.

getPodcasts answers the NRK provider's stored list (podcasts.json's value); getPodcastPlayback and putPodcastProgress
ask NRK as they're asked, here faked (tests/fake_nrk.py), with the owner's NRK session.
"""

import io
import json

import pytest
from countdown_api import fixtures
from countdown_api import keys as store_keys
from countdown_api.models import PodcastPlayback

from broker.clients import nrk, pocket_id
from broker.db import db
from broker.models import Device, DeviceConfig, NrkSession
from tests import fake_nrk
from tests.routes.test_touchscreens import TOUCHSCREEN, _auth, _paired, _registered

PODCASTS = fixtures.load("podcasts.json")
SHOW, EPISODE = PODCASTS["podcast_id"], PODCASTS["episode_id"]
PLAYBACK_URL = f"/api/devices/podcasts/{SHOW}/episodes/{EPISODE}"
PROGRESS_URL = f"{PLAYBACK_URL}/progress"
CONFIG_URL = "/api/devices/config"


@pytest.fixture
def fake(monkeypatch):
    return fake_nrk.FakeNrk().install(monkeypatch)


def _owner(app, device_id):
    with app.app_context():
        return db.session.get_one(Device, device_id).owner


@pytest.fixture
def linked(app, client, fake):
    """Return a paired touchscreen whose owner's account has NRK linked."""
    device_id = _paired(app, client)
    with app.app_context():
        fake_nrk.link(_owner(app, device_id))
    return device_id


# --- getPodcasts ---------------------------------------------------------------------------------


def test_the_podcasts_are_as_stored(app, client, linked):
    app.extensions["redis"].strings[store_keys.podcasts(linked)] = json.dumps(PODCASTS["value"])

    response = client.get("/api/devices/podcasts", headers=_auth())

    assert response.status_code == 200
    assert response.get_json() == PODCASTS["value"]


def test_none_stored_is_none(client, linked):
    assert client.get("/api/devices/podcasts", headers=_auth()).get_json() == PODCASTS["empty"]


def test_an_unpaired_device_has_no_podcasts(app, client):
    _registered(app, client)

    assert client.get("/api/devices/podcasts", headers=_auth()).status_code == 409


# --- getPodcastPlayback --------------------------------------------------------------------------


def test_the_playback_is_nrks_manifest_and_the_owners_progress(client, linked, fake):
    response = client.get(PLAYBACK_URL, headers=_auth())

    assert response.status_code == 200
    assert response.get_json() == PodcastPlayback.model_validate(PODCASTS["playback"]).model_dump(mode="json")
    assert ("manifest", EPISODE) in fake.calls
    assert ("episode_progress", fake_nrk.TOKEN, fake_nrk.NRK_USER, SHOW, EPISODE) in fake.calls
    assert fake_nrk.TOKEN not in response.get_data(as_text=True)


def test_an_owner_without_nrk_is_refused(app, client, fake):
    _paired(app, client)

    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 409
    assert client.put(PROGRESS_URL, json=PODCASTS["progress_report"], headers=_auth()).status_code == 409
    assert fake.calls == []


def test_an_unpaired_device_is_refused(app, client, fake):
    _registered(app, client)

    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 409


def test_an_episode_nrk_hasnt_is_not_found(client, linked, fake):
    fake.fail["manifest"] = nrk.NotFoundError("NRK has nothing for the manifest")

    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 404


def test_an_episode_nrk_cant_play_is_not_found(client, linked, monkeypatch):
    monkeypatch.setattr(nrk, "manifest", lambda _id: {**fake_nrk.MANIFEST, "playability": "nonPlayable"})

    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 404


def test_an_id_that_isnt_nrks_is_not_found(client, linked, fake):
    assert client.get(f"/api/devices/podcasts/{SHOW}/episodes/a.b", headers=_auth()).status_code == 404
    assert fake.calls == []


def test_nrk_failing_is_a_502(client, linked, fake):
    fake.fail["episode_progress"] = nrk.NrkError("NRK answered the progress with 500")

    response = client.get(PLAYBACK_URL, headers=_auth())

    assert response.status_code == 502


def test_a_refused_token_is_renewed_and_asked_again(app, client, linked, fake, monkeypatch):
    refusals = [nrk.SessionRefusedError("NRK refused the progress (401)")]
    answer = fake.episode_progress

    def episode_progress(*args):
        if refusals:
            raise refusals.pop()
        return answer(*args)

    monkeypatch.setattr(nrk, "episode_progress", episode_progress)
    renewed = nrk.Session(cookie="cookie-2", access_token="token-2", expires_at=4_000_000_000, user_id="nrk-sub-1")
    monkeypatch.setattr(nrk, "renew", lambda _cookie: renewed)

    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 200
    assert ("episode_progress", "token-2", "nrk-sub-1", SHOW, EPISODE) in fake.calls


def test_a_session_nrk_wont_renew_unlinks_it(app, client, linked, monkeypatch):
    with app.app_context():
        fake_nrk.link(_owner(app, linked), expires_at=0)

    def refused(_cookie):
        msg = "NRK refused the token (401)"
        raise nrk.SessionRefusedError(msg)

    monkeypatch.setattr(nrk, "renew", refused)

    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 409
    assert client.get("/api/devices/account", headers=_auth()).get_json()["nrk"] == {"linked": False}


# --- putPodcastProgress --------------------------------------------------------------------------


def test_the_position_goes_to_nrk(client, linked, fake):
    response = client.put(PROGRESS_URL, json=PODCASTS["progress_report"], headers=_auth())

    assert response.status_code == 204
    assert fake.puts == [(SHOW, EPISODE, "PT17M37S")]


@pytest.mark.parametrize("body", [{}, {"position_s": -1}, {"position_s": "1057"}, [1057]])
def test_a_body_that_isnt_a_report_is_refused(client, linked, fake, body):
    assert client.put(PROGRESS_URL, json=body, headers=_auth()).status_code == 400
    assert fake.puts == []


def test_nrk_refusing_the_position_is_a_502(client, linked, fake):
    fake.fail["put_progress"] = nrk.NrkError("NRK answered the progress with 500")

    assert client.put(PROGRESS_URL, json=PODCASTS["progress_report"], headers=_auth()).status_code == 502


# --- the config's podcasts -----------------------------------------------------------------------


def test_the_config_has_its_podcasts_on_with_nothing_pinned_by_default(client, linked):
    assert client.get(CONFIG_URL, headers=_auth()).get_json()["podcasts"] == {"enabled": True, "pinned": []}


def test_the_podcasts_section_saves_on_its_own(app, client, linked):
    etag = client.get(CONFIG_URL, headers=_auth()).headers["ETag"]
    section = TOUCHSCREEN["config"]["podcasts"]

    response = client.put(f"{CONFIG_URL}/podcasts", json=section, headers={**_auth(), "If-Match": etag})

    assert response.status_code == 200
    assert response.get_json()["podcasts"] == section
    with app.app_context():
        config = db.session.get_one(DeviceConfig, linked)
        assert (config.podcasts_enabled, config.podcasts_pinned) == (True, ["abels_taarn"])
    # The owner has NRK, so the NRK provider reads it.
    assert linked in app.extensions["redis"].sets["v1:sub:nrk"]


def test_podcasts_switched_off_take_it_out_of_the_nrk_providers_set(app, client, linked):
    etag = client.get(CONFIG_URL, headers=_auth()).headers["ETag"]

    client.put(f"{CONFIG_URL}/podcasts", json={"enabled": False}, headers={**_auth(), "If-Match": etag})

    assert linked not in app.extensions["redis"].sets.get("v1:sub:nrk", set())


def test_a_whole_save_keeps_the_podcasts_it_leaves_out_and_saves_those_it_sends(app, client, linked):
    current = client.get(CONFIG_URL, headers=_auth())
    sent = {key: value for key, value in current.get_json().items() if key != "podcasts"}
    assert client.put(CONFIG_URL, json=sent, headers=_auth()).get_json()["podcasts"]["enabled"] is True

    pinned = {**sent, "podcasts": {"enabled": True, "pinned": ["abels_taarn"]}}
    response = client.put(CONFIG_URL, json=pinned, headers=_auth())

    assert response.status_code == 200
    assert response.get_json()["podcasts"] == {"enabled": True, "pinned": ["abels_taarn"]}
    assert linked in app.extensions["redis"].sets["v1:sub:nrk"]


# --- the Account page ------------------------------------------------------------------------------


def test_the_account_page_offers_nrk(client, linked):
    page = client.get("/account").get_data(as_text=True)

    assert "NRK" in page
    assert 'action="/account/nrk/disconnect"' in page


def test_the_nrk_page_asks_for_radio_nrk_nos_session_cookie(app, client):
    _paired(app, client)

    page = client.get("/account/nrk").get_data(as_text=True)

    assert "<h1>Connect NRK</h1>" in page
    assert 'name="nrk_cookie"' in page
    assert 'name="nrk_password"' not in page
    assert 'class="sidebar"' not in page


@pytest.mark.parametrize(
    "pasted",
    [" nrk.login=1; nrk-auth-v2=s-0 ", "Cookie: nrk.login=1;nrk-auth-v2=s-0;", "nrk.login = 1 ; nrk-auth-v2 = s-0"],
)
def test_a_pasted_cookie_nrk_takes_is_kept_as_nrks_session(app, client, monkeypatch, pasted):
    device_id = _paired(app, client)
    renewed = []
    session = nrk.Session(cookie="cookie-1", access_token="token-1", expires_at=4_000_000_000, user_id="nrk-sub-1")

    def renew(cookie):
        renewed.append(cookie)
        return session

    monkeypatch.setattr(nrk, "renew", renew)

    response = client.post("/account/nrk", data={"nrk_cookie": pasted})

    assert response.headers["Location"] == "/account/nrk?linked=1"
    assert renewed == ["nrk.login=1; nrk-auth-v2=s-0"]
    with app.app_context():
        row = db.session.get_one(NrkSession, _owner(app, device_id))
        assert (row.cookie, row.access_token, row.nrk_user_id) == ("cookie-1", "token-1", "nrk-sub-1")
        stored = json.dumps([row.cookie_encrypted, row.access_token_encrypted])
    assert "cookie-1" not in stored
    assert "token-1" not in stored
    assert device_id in app.extensions["redis"].sets["v1:sub:nrk"]
    assert "<strong>Connected.</strong>" in client.get(response.headers["Location"]).get_data(as_text=True)


def test_an_uploaded_cookie_export_is_read_like_a_paste(app, client, monkeypatch):
    _paired(app, client)
    renewed = []
    session = nrk.Session(cookie="c", access_token="token-1", expires_at=4_000_000_000, user_id="nrk-sub-1")

    def renew(cookie):
        renewed.append(cookie)
        return session

    monkeypatch.setattr(nrk, "renew", renew)
    export = json.dumps([{"name": "nrk-auth-v2", "value": "s-0", "domain": "radio.nrk.no"}]).encode()

    response = client.post(
        "/account/nrk",
        data={"nrk_cookie": "", "nrk_file": (io.BytesIO(export), "cookies.json")},
        content_type="multipart/form-data",
    )

    assert response.headers["Location"] == "/account/nrk?linked=1"
    assert renewed == ["nrk-auth-v2=s-0"]


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (nrk.SessionRefusedError("NRK's session isn't signed in"), "refused"),
        (nrk.NrkError("Couldn't reach NRK for the session (ConnectionError)"), "unreachable"),
    ],
)
def test_a_cookie_that_fails_says_why_and_keeps_nothing(app, client, monkeypatch, caplog, error, says):
    device_id = _paired(app, client)

    def renew(_cookie):
        raise error

    monkeypatch.setattr(nrk, "renew", renew)

    response = client.post("/account/nrk", data={"nrk_cookie": "nrk-auth-v2=secret-cookie"})

    assert response.headers["Location"] == f"/account/nrk?error={says}"
    with app.app_context():
        assert db.session.get(NrkSession, _owner(app, device_id)) is None
    assert "secret-cookie" not in caplog.text


@pytest.mark.parametrize("pasted", ["", "   ", "nrk.login=", "just-a-value"])
def test_nothing_pasted_asks_again(app, client, pasted):
    _paired(app, client)

    response = client.post("/account/nrk", data={"nrk_cookie": pasted})

    assert response.headers["Location"] == "/account/nrk?error=empty"


def test_disconnecting_forgets_the_session_and_the_podcasts(app, client, linked):
    app.extensions["redis"].strings[store_keys.podcasts(linked)] = json.dumps(PODCASTS["value"])

    response = client.post("/account/nrk/disconnect")

    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(NrkSession, _owner(app, linked)) is None
    assert store_keys.podcasts(linked) not in app.extensions["redis"].strings
    assert client.get("/api/devices/account", headers=_auth()).get_json()["nrk"] == {"linked": False}


# --- the settings page ---------------------------------------------------------------------------


def test_a_touchscreens_page_has_its_podcasts_with_the_pinned_shows_titles(app, client, linked):
    with app.app_context():
        db.session.get_one(DeviceConfig, linked).podcasts_pinned = ["abels_taarn", "not_read_yet"]
        db.session.commit()
    store = app.extensions["redis"].strings
    store[store_keys.config(linked)] = json.dumps({**TOUCHSCREEN["config"], "device_id": linked})
    store[store_keys.podcasts(linked)] = json.dumps(PODCASTS["value"])

    page = client.get(f"/device/{linked}").get_data(as_text=True)

    assert 'data-section="podcasts"' in page
    assert 'name="podcasts_enabled"' in page
    assert 'value="abels_taarn,not_read_yet"' in page
    assert "<h4>Abels tårn</h4>" in page
    assert "<h4>not_read_yet</h4>" in page
    assert "podcast_picker.js" in page


def test_the_search_finds_nrks_podcasts(app, client, linked, fake):
    response = client.get("/podcasts/search?q=abels")

    assert response.status_code == 200
    assert response.get_json() == [
        {"id": "abels_taarn", "title": "Abels tårn", "image_url": "https://gfx.nrk.no/abels-600"}
    ]


def test_the_search_needs_someone_signed_in(anonymous_client, fake):
    assert anonymous_client.get("/podcasts/search?q=abels").status_code == 401
    assert fake.calls == []


def test_the_search_says_when_nrk_fails(client, linked, fake):
    fake.fail["search"] = nrk.NrkError("NRK answered the search with 503")

    response = client.get("/podcasts/search?q=abels")

    assert (response.status_code, response.get_json()) == (502, [])


def test_the_search_without_a_query_finds_none(client, linked, fake):
    response = client.get("/podcasts/search")

    assert (response.status_code, response.get_json()) == (200, [])
    assert fake.calls == []


def test_the_searchs_results_are_in_the_route_docs(client):
    operation = client.get("/apidoc/openapi.json").get_json()["paths"]["/podcasts/search"]["get"]

    assert {parameter["name"] for parameter in operation["parameters"]} == {"q"}
    assert "200" in operation["responses"]


# --- the podcasts group (PODCASTS_GROUP) ---------------------------------------------------------


@pytest.fixture
def podcasts_group(app, monkeypatch):
    """Set PODCASTS_GROUP, with Pocket ID saying the owner is in the groups the test adds (none to start with)."""
    app.config["PODCASTS_GROUP"] = "podcasts"
    groups: set[str] = set()
    monkeypatch.setattr(pocket_id, "groups_of", lambda _user_id: frozenset(groups))
    return groups


def test_a_member_is_told_nrk_is_linked_and_plays(client, linked, podcasts_group):
    podcasts_group.add("podcasts")

    assert client.get("/api/devices/account", headers=_auth()).get_json()["nrk"] == {"linked": True}
    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 200


def test_a_non_member_is_told_nrk_isnt_linked_and_is_refused(client, linked, fake, podcasts_group):
    podcasts_group.add("countdown")

    assert client.get("/api/devices/account", headers=_auth()).get_json()["nrk"] == {"linked": False}
    assert client.get(PLAYBACK_URL, headers=_auth()).status_code == 409
    assert client.put(PROGRESS_URL, json=PODCASTS["progress_report"], headers=_auth()).status_code == 409
    assert fake.calls == []


@pytest.mark.parametrize(("groups", "subscribed"), [({"podcasts"}, True), ({"countdown"}, False)])
def test_only_a_members_touchscreen_is_in_the_nrk_set(app, client, linked, podcasts_group, groups, subscribed):
    podcasts_group.update(groups)
    etag = client.get(CONFIG_URL, headers=_auth()).headers["ETag"]

    client.put(f"{CONFIG_URL}/podcasts", json={"enabled": True}, headers={**_auth(), "If-Match": etag})

    assert (linked in app.extensions["redis"].sets.get("v1:sub:nrk", set())) is subscribed


def test_the_nrk_page_is_only_for_a_member(app, client, podcasts_group):
    _paired(app, client)

    assert client.get("/account/nrk").status_code == 404
    assert client.get("/account/nrk", headers={"Remote-Groups": "countdown"}).status_code == 404
    assert client.post("/account/nrk", data={"nrk_cookie": "nrk.login=1"}).status_code == 404
    assert client.get("/account/nrk", headers={"Remote-Groups": "countdown, podcasts"}).status_code == 200


def test_the_account_page_offers_nrk_only_to_a_member(client, linked, podcasts_group):
    member = client.get("/account", headers={"Remote-Groups": "countdown,podcasts"}).get_data(as_text=True)
    other = client.get("/account", headers={"Remote-Groups": "countdown"}).get_data(as_text=True)

    assert 'action="/account/nrk/disconnect"' in member
    assert "Podcasts" in member
    assert 'action="/account/nrk/disconnect"' not in other
    assert "Podcasts" not in other


def test_a_touchscreens_page_has_podcasts_only_for_a_member(client, linked, podcasts_group):
    member = client.get(f"/device/{linked}", headers={"Remote-Groups": "podcasts"}).get_data(as_text=True)
    other = client.get(f"/device/{linked}").get_data(as_text=True)

    assert 'data-section="podcasts"' in member
    assert 'data-section="podcasts"' not in other
