"""Test clips.purge: a week on, or once deleted, a clip's message is redacted, its file deleted and its row dropped.

A file is deleted only once no row that's kept has it, and a row whose clean-up fails waits for the next purge.
"""

import threading
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from broker.db import db
from broker.models import Clip
from broker.services import clips
from tests.routes import test_clips
from tests.routes.test_clips import _inbox, _send

# The routes' tests' fixture: clips on, a fake homeserver, the contract example's touchscreens.
homeserver = test_clips.homeserver

KITCHEN = "1b2c3d4e5f60"
SCREEN = "2c3d4e5f6071"


def _ids(app) -> set[str]:
    with app.app_context():
        return {clip.id for clip in db.session.query(Clip)}


def _purge(app, now=None) -> int:
    with app.app_context():
        return clips.purge(now)


def test_a_clip_a_week_old_is_redacted_its_file_deleted_and_its_rows_dropped(app, client, homeserver):
    assert _send(client).status_code == 201

    assert _purge(app) == 0  # nothing is due yet
    assert len(homeserver.messages()) == 2

    assert _purge(app, datetime.now(UTC) + clips.RETENTION + timedelta(seconds=1)) == 2
    assert homeserver.messages() == []
    assert homeserver.media == {}
    assert _ids(app) == set()


def test_a_deleted_clips_file_stays_while_another_inbox_has_it(app, client, homeserver):
    assert _send(client).status_code == 201
    [clip] = _inbox(client, KITCHEN)
    client.delete(
        f"/api/devices/clips/{clip['id']}", headers={"Authorization": f"Bearer secret-of-{KITCHEN}-long-enough"}
    )

    assert _purge(app) == 1

    assert len(homeserver.messages()) == 1  # the other recipient's
    assert len(homeserver.media) == 1
    assert len(_inbox(client, SCREEN)) == 1
    assert homeserver.admin_commands == []

    [other] = _inbox(client, SCREEN)
    client.delete(
        f"/api/devices/clips/{other['id']}", headers={"Authorization": f"Bearer secret-of-{SCREEN}-long-enough"}
    )
    assert _purge(app) == 1
    assert homeserver.media == {}
    assert len(homeserver.admin_commands) == 1


def test_a_redaction_that_fails_is_tried_again_and_the_file_waits_for_it(app, client, homeserver):
    assert _send(client).status_code == 201
    later = datetime.now(UTC) + clips.RETENTION + timedelta(seconds=1)
    homeserver.failing.add("redact")

    assert _purge(app, later) == 0
    assert len(homeserver.media) == 1
    assert len(_ids(app)) == 2

    homeserver.failing.clear()
    assert _purge(app, later) == 2
    assert homeserver.media == {}


def test_a_file_that_cant_be_deleted_keeps_its_rows_but_isnt_redacted_twice(app, client, homeserver):
    assert _send(client).status_code == 201
    later = datetime.now(UTC) + clips.RETENTION + timedelta(seconds=1)
    homeserver.rooms["!admins:vorkinn.org"].members.clear()  # the bot isn't an admin (yet)

    assert _purge(app, later) == 0
    assert len(_ids(app)) == 2
    redactions = [call for call in homeserver.calls if call[0] == "redact"]
    assert len(redactions) == 2

    homeserver.make_bot_admin()
    assert _purge(app, later) == 2
    assert [call for call in homeserver.calls if call[0] == "redact"] == redactions
    assert homeserver.media == {}


def test_a_message_the_homeserver_no_longer_has_counts_as_redacted(app, client, homeserver):
    assert _send(client, recipients=[KITCHEN]).status_code == 201
    homeserver.events.clear()

    assert _purge(app, datetime.now(UTC) + clips.RETENTION + timedelta(seconds=1)) == 1


def test_the_purge_thread_purges_only_while_clips_are_on(app, homeserver):
    stop = threading.Event()
    rounds = []

    def purge_once():
        rounds.append(app.config["MATRIX_AS_TOKEN"])
        app.config["MATRIX_AS_TOKEN"] = ""  # switched off before the next round

    with patch.object(clips, "purge", side_effect=purge_once):
        waits = iter([False, False, True])
        with patch.object(stop, "wait", side_effect=lambda _s: next(waits)):
            clips.purge_forever(app, stop, interval_s=0)

    assert rounds == ["as-token-for-tests"]  # the second round found clips off


def test_the_purge_thread_outlives_a_failed_round(app, homeserver, caplog):
    stop = threading.Event()
    waits = iter([False, False, True])

    with (
        patch.object(clips, "purge", side_effect=[RuntimeError("database"), 0]) as purge,
        patch.object(stop, "wait", side_effect=lambda _s: next(waits)),
    ):
        clips.purge_forever(app, stop, interval_s=0)

    assert purge.call_count == 2
    assert "Couldn't purge" in caplog.text


def test_start_purge_runs_it_in_a_daemon_thread(app):
    with patch.object(clips, "purge_forever") as purge_forever:
        thread = clips.start_purge(app)
        thread.join(1)

    assert thread.daemon
    assert purge_forever.call_args.args[0] is app
