"""The NRK provider (broker/providers/nrk.py): NRK faked (tests/fake_nrk.py), Redis faked, the database a real one.

The store contract's podcasts.json is the stored shape: the example touchscreen's owner's favourite (Dagsnytt 18),
then its pinned show (Abels tårn), as touchscreen.json's config pins it.
"""

from datetime import datetime

import fakeredis
import pytest
from countdown_api import fixtures
from countdown_api import keys as store_keys
from countdown_api.models import StoredPodcasts

from broker import create_app
from broker.clients import nrk as client
from broker.db import db
from broker.models import Device, DeviceConfig, NrkSession
from broker.providers import nrk
from broker.providers.nrk import NrkProvider
from broker.services import nrk_session
from tests import fake_nrk

PODCASTS = fixtures.load("podcasts.json")
TOUCHSCREEN = fixtures.load("touchscreen.json")
DEVICE = PODCASTS["device_id"]
OWNER = "owner-1"
NOW = datetime.fromisoformat(PODCASTS["value"]["fetched_at"])


@pytest.fixture
def store(app):
    store = fakeredis.FakeRedis(decode_responses=True)
    # What an unlinking deletes, it deletes in the app's store.
    app.extensions["redis"] = store
    return store


@pytest.fixture
def fake(monkeypatch):
    return fake_nrk.FakeNrk().install(monkeypatch)


@pytest.fixture
def touchscreen(app, store):
    with app.app_context():
        device = Device(device_id=DEVICE, type="touchscreen", created_at=NOW, paired_at=NOW, owner=OWNER)
        device.config = DeviceConfig(podcasts_pinned=TOUCHSCREEN["config"]["podcasts"]["pinned"])
        db.session.add(device)
        db.session.commit()
        fake_nrk.link(OWNER)
    store.sadd(store_keys.subscription(store_keys.NRK), DEVICE)


@pytest.fixture
def provider(app, store, touchscreen, fake):
    return NrkProvider(app, store, clock=NOW.timestamp)


def stored(store, device_id=DEVICE):
    value = store.get(store_keys.podcasts(device_id))
    return None if value is None else StoredPodcasts.model_validate_json(value)


def test_writes_the_favourites_then_the_pinned_shows_as_the_contracts_example(provider, store):
    assert provider.run_cycle() == 1

    assert stored(store) == StoredPodcasts.model_validate(PODCASTS["value"])
    assert 0 < store.ttl(store_keys.podcasts(DEVICE)) <= nrk.TTL_S == PODCASTS["ttl_s"]


def test_asks_nrk_as_the_owner_for_their_favourites_and_progress(provider, fake):
    provider.run_cycle()

    assert ("favourites", fake_nrk.TOKEN, fake_nrk.NRK_USER) in fake.calls
    assert ("episodes", "dagsnytt_atten", "20") in fake.calls
    progress = [call for call in fake.calls if call[0] == "progresses"]
    assert [call[3].split("?")[0] for call in progress] == [
        "/radio/userdata/{userId}/progress/podcast/dagsnytt_atten",
        "/radio/userdata/{userId}/progress/podcast/abels_taarn",
    ]


def test_a_pinned_favourite_is_listed_once_as_a_favourite(app, provider, store):
    with app.app_context():
        db.session.get_one(DeviceConfig, DEVICE).podcasts_pinned = ["dagsnytt_atten"]
        db.session.commit()

    provider.run_cycle()

    assert [(show.id, show.pinned) for show in stored(store).shows] == [("dagsnytt_atten", False)]


def test_a_show_nrk_hasnt_is_left_out(app, provider, store):
    with app.app_context():
        db.session.get_one(DeviceConfig, DEVICE).podcasts_pinned = ["gone_show", "abels_taarn"]
        db.session.commit()

    provider.run_cycle()

    assert [show.id for show in stored(store).shows] == ["dagsnytt_atten", "abels_taarn"]


def test_nrk_down_keeps_what_was_stored(provider, store, fake):
    provider.run_cycle()
    before = store.get(store_keys.podcasts(DEVICE))
    fake.fail["episodes"] = client.NrkError("NRK answered a show's episodes with 503")

    assert provider.run_cycle() == 0

    assert store.get(store_keys.podcasts(DEVICE)) == before


def test_podcasts_switched_off_are_not_read(app, provider, store, fake):
    with app.app_context():
        db.session.get_one(DeviceConfig, DEVICE).podcasts_enabled = False
        db.session.commit()

    assert provider.run_cycle() == 0
    assert fake.calls == []


def test_a_nudge_reads_only_the_devices_that_changed(app, provider, fake):
    provider.run_cycle()
    asked = len(fake.calls)
    provider.nudged = True

    provider.run_cycle()
    assert len(fake.calls) == asked

    with app.app_context():
        db.session.get_one(DeviceConfig, DEVICE).podcasts_pinned = []
        db.session.commit()
    provider.run_cycle()
    assert len(fake.calls) > asked


def test_a_nudge_reads_a_device_whose_list_a_new_link_deleted(app, provider, store):
    provider.run_cycle()
    with app.app_context():
        # Signing in to NRK again (or unlinking and linking) deletes the list but changes nothing the device wants.
        nrk_session.unlink(OWNER)
        fake_nrk.link(OWNER)
    assert stored(store) is None
    provider.nudged = True

    assert provider.run_cycle() == 1
    assert stored(store) == StoredPodcasts.model_validate(PODCASTS["value"])


def test_a_token_about_to_expire_is_renewed_first(app, provider, monkeypatch, fake):
    with app.app_context():
        fake_nrk.link(OWNER, expires_at=0)
    renewed = client.Session(cookie="cookie-2", access_token="token-2", expires_at=4_000_000_000, user_id="nrk-sub-1")
    monkeypatch.setattr(client, "renew", lambda cookie: renewed if cookie == fake_nrk.COOKIE else None)

    provider.run_cycle()

    assert ("favourites", "token-2", "nrk-sub-1") in fake.calls
    with app.app_context():
        session = db.session.get_one(NrkSession, OWNER)
        assert (session.access_token, session.cookie) == ("token-2", "cookie-2")


def test_a_session_nrk_wont_renew_is_unlinked_with_its_podcasts(app, provider, store, monkeypatch, caplog):
    provider.run_cycle()
    with app.app_context():
        fake_nrk.link(OWNER, expires_at=0)

    def refused(cookie):
        msg = "NRK refused the token (401)"
        raise client.SessionRefusedError(msg)

    monkeypatch.setattr(client, "renew", refused)

    assert provider.run_cycle() == 0

    with app.app_context():
        assert db.session.get(NrkSession, OWNER) is None
    assert stored(store) is None
    assert DEVICE not in store.smembers(store_keys.subscription(store_keys.NRK))
    assert fake_nrk.COOKIE not in caplog.text
    assert fake_nrk.TOKEN not in caplog.text


def test_runs_in_the_brokers_app():
    served = []

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(nrk.loop, "serve", lambda *args: served.append(args))
        nrk.main()

    assert served == [(NrkProvider, create_app)]
