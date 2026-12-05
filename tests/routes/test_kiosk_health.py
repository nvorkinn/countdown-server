"""A touchscreen kiosk's health report (POST /api/devices/health): forwarded to VictoriaMetrics and VictoriaLogs.

The forwarding itself (best-effort, in the background, a failing destination logged) is services/telemetry.py's, which
tests/routes/test_frames.py covers through the screens' polls; here, what a kiosk's report becomes.
"""

import copy
import json
from datetime import UTC, datetime

import pytest
from countdown_api import fixtures

from broker.services import telemetry

REPORT = fixtures.load("kiosk_health.json")["report"]
TOUCHSCREEN = fixtures.load("touchscreen.json")
URL = "/api/devices/health"
LOGS_URL = "http://127.0.0.1:9428/insert/jsonline?_stream_fields=service,host&_msg_field=_msg&_time_field=_time"
METRICS_URL = "http://127.0.0.1:8428/write"


class _Response:
    def raise_for_status(self):
        pass


class _Inline:
    """Stands in for the executor, so forwarding has finished by the time the response is back."""

    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture
def shipped(monkeypatch):
    """Run forwarding inline and record each (url, kwargs) the broker posts."""
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return _Response()

    monkeypatch.setattr(telemetry, "_executor", _Inline())
    monkeypatch.setattr(telemetry.requests, "post", fake_post)
    return calls


@pytest.fixture
def kiosk(client):
    """Register the contract's touchscreen; return (its device id, its secret)."""
    response = client.post("/api/devices/register", json=TOUCHSCREEN["registration"])
    assert response.status_code == 201
    return response.get_json()["device_id"], TOUCHSCREEN["registration"]["secret"]


def _report(client, secret, body=REPORT):
    return client.post(URL, json=body, headers={"Authorization": f"Bearer {secret}"})


def _metrics(shipped):
    [call] = [kwargs for url, kwargs in shipped if url == METRICS_URL]
    assert call["headers"] == {"Content-Type": "text/plain"}
    measurement, fields = call["data"].decode().split(" ")
    return measurement, dict(field.split("=") for field in fields.split(","))


def _logs(shipped):
    [call] = [kwargs for url, kwargs in shipped if url == LOGS_URL]
    assert call["headers"] == {"Content-Type": "application/json"}
    return [json.loads(line) for line in call["data"].decode().split("\n")]


def test_a_report_is_taken_and_forwarded_to_both(client, kiosk, shipped):
    response = _report(client, kiosk[1])

    assert response.status_code == 204
    assert response.data == b""
    assert sorted(url for url, _ in shipped) == sorted([METRICS_URL, LOGS_URL])


def test_the_numbers_are_one_kiosk_line_for_the_device(client, kiosk, shipped):
    device_id, secret = kiosk

    _report(client, secret)

    measurement, fields = _metrics(shipped)
    assert measurement == f"kiosk,device_id={device_id}"
    assert fields == {
        "uptime_s": "86400i",
        "memory_available_bytes": "1288490188i",
        "memory_total_bytes": "4089446400i",
        "data_free_bytes": "21474836480i",
        "kiosk_server_restarts": "1i",
        "watchdog_restarts": "0i",
        "update_behind": "1i",
        "update_installed": "1i",
        "failed_versions": "1i",
        "events": "2i",
        "home_assistant_up": "1i",
        "spotify_up": "0i",
        "nightly_at": f"{int(datetime(2026, 12, 5, 3, 12, 44, tzinfo=UTC).timestamp())}i",
        "nightly_ok": "1i",
    }


@pytest.mark.parametrize(("result", "ok"), [("up_to_date", 1), ("offered", 1), ("failed", 0), ("rolled_back", 0)])
def test_a_failed_or_rolled_back_nightly_run_is_not_ok(client, kiosk, shipped, result, ok):
    body = copy.deepcopy(REPORT)
    body["nightly"]["result"] = result

    _report(client, kiosk[1], body)

    assert _metrics(shipped)[1]["nightly_ok"] == f"{ok}i"


def test_a_kiosk_up_to_date_with_no_nightly_run_yet_and_nothing_off(client, kiosk, shipped):
    body = copy.deepcopy(REPORT)
    body["nightly"] = None
    body["versions"] = {"running": "2026.12.3", "installed": None, "latest": "2026.12.3", "failed": []}
    body["connections"] = {"home_assistant": "off", "spotify": "connected"}

    _report(client, kiosk[1], body)

    fields = _metrics(shipped)[1]
    assert (fields["update_behind"], fields["update_installed"], fields["failed_versions"]) == ("0i", "0i", "0i")
    # Nothing to alert on: no nightly run to date, and a connection switched off has no number.
    assert {"nightly_at", "nightly_ok", "home_assistant_up"}.isdisjoint(fields)
    assert fields["spotify_up"] == "1i"


def test_a_kiosk_that_has_not_checked_for_updates_is_not_behind(client, kiosk, shipped):
    body = copy.deepcopy(REPORT)
    body["versions"]["latest"] = None

    _report(client, kiosk[1], body)

    assert _metrics(shipped)[1]["update_behind"] == "0i"


def test_the_logs_are_a_heartbeat_then_each_event_at_its_own_level_and_time(client, kiosk, shipped):
    device_id, secret = kiosk

    _report(client, secret)

    heartbeat, *events = _logs(shipped)
    stamp = {"service": "countdown-kiosk", "host": device_id, "device_id": device_id}
    assert (
        heartbeat.items()
        >= {
            **stamp,
            "level": "info",
            "event": "heartbeat",
            "_msg": "heartbeat: running 2026.12.1, 2026.12.3 available; nightly update installed",
            "version": "2026.12.1",
            "version_installed": "2026.12.2",
            "version_latest": "2026.12.3",
            "versions_failed": "2026.11.4",
            "nightly_result": "installed",
            "nightly_at": "2026-12-05T03:12:44+00:00",
            "home_assistant": "connected",
            "spotify": "disconnected",
        }.items()
    )
    assert events == [
        {
            **stamp,
            "_time": "2026-12-05T03:10:02.000+00:00",
            "_msg": "Spotify token refresh failed: HTTP 503; retrying in 60 seconds",
            "level": "warn",
            "unit": "kiosk-server.service",
        },
        {
            **stamp,
            "_time": "2026-12-05T03:12:40.000+00:00",
            "_msg": "Home Assistant ping failed: connection refused",
            "level": "error",
        },
    ]


def test_the_heartbeat_leaves_out_what_the_kiosk_does_not_have(client, kiosk, shipped):
    body = copy.deepcopy(REPORT)
    body["nightly"] = None
    body["versions"] = {"running": "2026.12.1", "installed": None, "latest": None, "failed": []}
    body["events"] = []

    _report(client, kiosk[1], body)

    [heartbeat] = _logs(shipped)
    assert heartbeat["_msg"] == "heartbeat: running 2026.12.1"
    assert {"version_installed", "version_latest", "versions_failed", "nightly_at", "nightly_result"}.isdisjoint(
        heartbeat
    )


def test_a_report_needs_the_devices_secret(client, kiosk, shipped):
    assert client.post(URL, json=REPORT).status_code == 401
    assert _report(client, "not-a-secret-anyone-registered").status_code == 401
    assert shipped == []


def test_an_epaper_screen_reports_with_its_poll_instead(client, register_device, shipped):
    _, secret = register_device()

    response = _report(client, secret)

    assert response.status_code == 409
    assert "POST /api/frame" in response.get_json()["error"]
    assert shipped == []


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda body: body.pop("versions"), id="missing-versions"),
        pytest.param(lambda body: body.update(uptime_s=-1), id="negative-uptime"),
        pytest.param(lambda body: body["nightly"].update(result="maybe"), id="unknown-result"),
        pytest.param(lambda body: body["connections"].update(spotify="up"), id="unknown-connection"),
        pytest.param(lambda body: body["events"][0].update(level="info"), id="info-event"),
        pytest.param(lambda body: body.update(events=body["events"] * 101), id="too-many-events"),
        pytest.param(lambda body: body.update(extra=1), id="unknown-field"),
    ],
)
def test_a_report_the_contract_does_not_allow_is_a_400_and_forwards_nothing(client, kiosk, shipped, change):
    body = copy.deepcopy(REPORT)
    change(body)

    response = _report(client, kiosk[1], body)

    assert response.status_code == 400
    assert set(response.get_json()) == {"error"}
    assert shipped == []
