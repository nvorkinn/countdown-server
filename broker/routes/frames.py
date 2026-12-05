"""A screen's frames: the screen polls for the one the render pool drew, and reports its logs and metrics."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, TypeGuard

from flask import Blueprint, Response, jsonify, request

from broker.api_docs import ErrorBody, spec
from broker.api_docs import Response as Responses
from broker.auth import require_device_auth
from broker.db import db
from broker.models import Device
from broker.services import frame_record, pace, pairing, telemetry

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

bp = Blueprint("frames", __name__, url_prefix="/api")

# How long a screen with no frame sleeps at most: the pool's first render of it (a screen just paired, or a Redis that
# restarted) lands within the minute.
NO_FRAME_RETRY_S = 10

# What the screen writes where its device_id goes in its line protocol; it can't know it itself.
DEVICE_ID_PLACEHOLDER = "{device_id}"
DEVICE_LOG_SERVICE = "countdown-esp32"


@bp.post("/frame")
@require_device_auth
# Only the answers have models: the body (the contract's FrameReport) is read by the view, as a report the broker
# can't forward never fails the poll, nor does a poll with no body. The frame (200) is bytes, and a 304 empty.
@spec.validate(resp=Responses(HTTP_200=None, HTTP_304=None, HTTP_404=ErrorBody, HTTP_409=ErrorBody))
def post_frame(device_id: str) -> ResponseReturnValue:
    """Serve the screen its current frame, and forward what it logged and measured since its last poll.

    The screen polls this, with If-None-Match once it has a frame: 200 with the frame, 304 if it has it, 404 with none
    yet. Every answer carries Retry-After (services/pace.py), so its loop is just "handle the status, sleep
    Retry-After". Its logs and metrics are forwarded without making it wait.

    A touchscreen has no frames (it draws itself, from GET /api/devices/config): it's a 409.
    """
    device = db.session.get_one(Device, device_id)
    if device.type == "touchscreen":
        return jsonify(error="a touchscreen has no frames; it reads its config from GET /api/devices/config"), 409
    # A screen still waiting to be paired always has a code to show, however long its owner takes.
    pairing.ensure_code(device_id)
    body = request.get_json(silent=True)
    if isinstance(body, dict):
        metrics, logs = body.get("metrics"), body.get("logs")
        if isinstance(metrics, str) and metrics.strip():
            # replace, not str.format: braces elsewhere in the text must not be able to raise.
            telemetry.forward_metrics(metrics.replace(DEVICE_ID_PLACEHOLDER, device_id))
        if isinstance(logs, list) and logs:
            telemetry.forward_logs(_log_records(logs, device_id, datetime.now(UTC)))
    return _frame_response(device_id)


def _log_records(logs: list, device_id: str, received_at: datetime) -> list[dict]:
    """Turn a screen's log entries into VictoriaLogs records (services/telemetry.py).

    The screen has no clock, only the milliseconds it has been up, so a line is dated by how long before this
    report it was written: the report arrived just after its newest line.
    """
    entries = [entry if isinstance(entry, dict) else {"_msg": str(entry)} for entry in logs]
    uptimes = [uptime for e in entries if _is_number(uptime := e.get("uptime_ms"))]
    newest = max(uptimes, default=0)
    records = []
    for entry in entries:
        uptime = entry.get("uptime_ms")
        age_ms = newest - uptime if _is_number(uptime) else 0
        at = received_at - timedelta(milliseconds=age_ms)
        records.append(telemetry.log_record(entry, service=DEVICE_LOG_SERVICE, device_id=device_id, at=at))
    return records


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _frame_response(device_id: str) -> ResponseReturnValue:
    shown = frame_record.head(device_id)
    sleep_s = pace.retry_after(device_id)
    if shown is None:
        return _no_frame(sleep_s)
    resp = Response(mimetype="application/octet-stream")
    resp.set_etag(shown.etag)
    resp.headers["Retry-After"] = str(sleep_s)
    # make_conditional only looks at GET and HEAD, so a POST answers its 304 itself.
    if request.if_none_match.contains_weak(shown.etag):
        return Response(status=304, headers={"ETag": resp.headers["ETag"], "Retry-After": resp.headers["Retry-After"]})
    # Only now the frame itself, so a 304 never reads it.
    frame = frame_record.frame_of(device_id, shown.etag)
    if frame is None:
        # The record went, or changed, since its etag was read: serve it whole as it is now, if there is one.
        latest = frame_record.read(device_id)
        if latest is None or latest.frame is None:
            return _no_frame(sleep_s)
        resp.set_etag(latest.etag)
        frame = latest.frame
    resp.set_data(frame)
    return resp


def _no_frame(sleep_s: int) -> ResponseReturnValue:
    """Answer a screen that has no frame yet: 404, and ask again in at most NO_FRAME_RETRY_S."""
    return jsonify(error="no frame yet"), 404, {"Retry-After": str(min(sleep_s, NO_FRAME_RETRY_S))}
