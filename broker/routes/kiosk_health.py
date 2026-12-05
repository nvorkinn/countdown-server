"""A touchscreen kiosk's health report: its state now, and its warnings and errors since its last report.

The kiosk's web app sends it (POST /api/devices/health, the store contract's reportHealth, a KioskHealthReport) every
15 minutes or so and after each nightly update run. The broker stamps the device's id on it and forwards it
(services/telemetry.py), so nothing is stored here:

- to VictoriaMetrics, one `kiosk` line of numbers (KIOSK_MEASUREMENT; vmui names them `kiosk_<field>`), which the
  alerts read: no report for 12 hours (the last sample of `kiosk_uptime_s`), no nightly run for 26 hours
  (`kiosk_nightly_at`), behind the latest version for two nights (`kiosk_update_behind`), a failed or rolled back
  update (`kiosk_nightly_ok`, `kiosk_failed_versions`) and kiosk-server crash looping (the increase in
  `kiosk_kiosk_server_restarts` over an hour);
- to VictoriaLogs, a heartbeat line (level info, with the versions, the nightly run and the connections as fields)
  and each warning and error the kiosk sent, at its own level and time, all as `service=countdown-kiosk` and
  `host=<device id>`.

An e-paper screen reports with its poll instead (routes/frames.py): here it's a 409.
"""

from datetime import UTC, datetime
from typing import Any

from countdown_api.models import KioskEvent, KioskHealthReport
from flask import Blueprint, jsonify
from flask import Response as FlaskResponse

from broker.api_docs import ErrorBody, Response, parsed_json, spec
from broker.auth import require_device_auth
from broker.db import db
from broker.models import Device
from broker.services import telemetry

bp = Blueprint("kiosk_health", __name__, url_prefix="/api/devices")

KIOSK_MEASUREMENT = "kiosk"
KIOSK_LOG_SERVICE = "countdown-kiosk"
# A nightly run that left the kiosk without the update it found.
FAILED_NIGHTLY_RESULTS = {"failed", "rolled_back"}
# A connection's state as a number; one that's off (not set up, or switched off) has no number at all.
CONNECTION_UP = {"connected": 1, "disconnected": 0}


# The view's return type is spelled out, not ResponseReturnValue: spec.validate resolves its annotations at run time.
@bp.post("/health")
@require_device_auth
@spec.validate(json=KioskHealthReport, resp=Response(HTTP_204=None, HTTP_409=ErrorBody))
def report_health(device_id: str) -> tuple[FlaskResponse | str, int]:
    """Take a touchscreen kiosk's health report, and forward it to VictoriaMetrics and VictoriaLogs.

    204 once taken, whether or not it could be forwarded: forwarding happens after the answer, best-effort. An
    e-paper screen reports with its poll (POST /api/frame), so is a 409.
    """
    device = db.session.get_one(Device, device_id)
    if device.type != "touchscreen":
        return jsonify(error="an e-paper screen reports with its poll, POST /api/frame"), 409
    report = parsed_json(KioskHealthReport)
    now = datetime.now(UTC)
    telemetry.forward_metrics(metrics_line(report, device_id))
    telemetry.forward_logs(log_records(report, device_id, now))
    return "", 204


def metrics_line(report: KioskHealthReport, device_id: str) -> str:
    """Return the report's numbers as one line of InfluxDB line protocol, the `kiosk` measurement."""
    versions, nightly = report.versions, report.nightly
    fields: dict[str, int] = {
        "uptime_s": report.uptime_s,
        "memory_available_bytes": report.memory_available_bytes,
        "memory_total_bytes": report.memory_total_bytes,
        "data_free_bytes": report.data_free_bytes,
        "kiosk_server_restarts": report.restarts.kiosk_server,
        "watchdog_restarts": report.restarts.watchdog,
        "update_behind": int(versions.latest is not None and versions.latest != versions.running),
        "update_installed": int(versions.installed is not None),
        "failed_versions": len(versions.failed),
        "events": len(report.events),
    }
    for name, state in (("home_assistant", report.connections.home_assistant), ("spotify", report.connections.spotify)):
        if state in CONNECTION_UP:
            fields[f"{name}_up"] = CONNECTION_UP[state]
    if nightly is not None:
        fields["nightly_at"] = int(_aware(nightly.at).timestamp())
        fields["nightly_ok"] = int(nightly.result not in FAILED_NIGHTLY_RESULTS)
    # A device id is hex, so needs no escaping as a tag.
    values = ",".join(f"{name}={value}i" for name, value in fields.items())
    return f"{KIOSK_MEASUREMENT},device_id={device_id} {values}"


def log_records(report: KioskHealthReport, device_id: str, now: datetime) -> list[dict[str, Any]]:
    """Return the report as VictoriaLogs records: its heartbeat, dated now, then each of its events at its own time."""
    return [
        telemetry.log_record(_heartbeat(report), service=KIOSK_LOG_SERVICE, device_id=device_id, at=now),
        *(
            telemetry.log_record(_event(event), service=KIOSK_LOG_SERVICE, device_id=device_id, at=_aware(event.at))
            for event in report.events
        ),
    ]


def _heartbeat(report: KioskHealthReport) -> dict[str, Any]:
    versions, nightly = report.versions, report.nightly
    message = f"heartbeat: running {versions.running}"
    if versions.latest is not None and versions.latest != versions.running:
        message += f", {versions.latest} available"
    if nightly is not None:
        message += f"; nightly update {nightly.result.replace('_', ' ')}"
    entry: dict[str, Any] = {
        "_msg": message,
        "level": "info",
        "event": "heartbeat",
        "version": versions.running,
        "version_installed": versions.installed,
        "version_latest": versions.latest,
        "versions_failed": ",".join(versions.failed) or None,
        "nightly_at": _aware(nightly.at).isoformat() if nightly else None,
        "nightly_result": nightly.result if nightly else None,
        "home_assistant": report.connections.home_assistant,
        "spotify": report.connections.spotify,
        "kiosk_server_restarts": report.restarts.kiosk_server,
        "watchdog_restarts": report.restarts.watchdog,
        "uptime_s": report.uptime_s,
    }
    # VictoriaLogs has no null: a field with no value is left out.
    return {key: value for key, value in entry.items() if value is not None}


def _event(event: KioskEvent) -> dict[str, Any]:
    entry: dict[str, Any] = {"_msg": event.msg, "level": event.level}
    if event.unit:
        entry["unit"] = event.unit
    return entry


def _aware(at: datetime) -> datetime:
    """Return `at` with a time zone: one sent without is taken as UTC."""
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)
