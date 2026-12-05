"""What the devices report: forwarded to VictoriaMetrics (numbers) and VictoriaLogs (log lines), best-effort.

An e-paper screen reports with its poll (routes/frames.py) and a touchscreen kiosk with its health report
(routes/kiosk_health.py). Both go through here, so a device's lines carry the same fields wherever they came from:
`service` (which kind of device), `host` and `device_id` (which one), `level` and `_msg`, all set by the broker from
the device it authenticated, so a device can't claim to be another.

Forwarding never makes a device wait or fail: each POST runs on a small thread pool, and one that fails is logged and
dropped.
"""

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import requests

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

# Where the reports go: VictoriaLogs' JSON lines endpoint and VictoriaMetrics' InfluxDB line protocol endpoint, both on
# the host's loopback by default (for running the broker on the host); the compose file points the broker at the two
# services by name with VICTORIA_LOGS_URL and VICTORIA_METRICS_URL.
FORWARD_TIMEOUT = 2
LOGS_URL_DEFAULT = "http://127.0.0.1:9428/insert/jsonline?_stream_fields=service,host&_msg_field=_msg&_time_field=_time"
METRICS_URL_DEFAULT = "http://127.0.0.1:8428/write"

# Names a device's log entry may carry its text under, in order of preference.
MESSAGE_KEYS = ("_msg", "log", "message", "msg")
# Set by the broker from what it knows, so a device can't claim them.
RESERVED_KEYS = {"service", "host", "device_id", "level", *MESSAGE_KEYS}
LEVELS = {"warning": "warn", "critical": "fatal", "err": "error", "trace": "debug"}
KNOWN_LEVELS = {"debug", "info", "warn", "error", "fatal"}

logger = logging.getLogger(__name__)
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="forward")


def log_record(entry: dict, *, service: str, device_id: str, at: datetime) -> dict:
    """Return a device's log entry as a VictoriaLogs record, dated `at` and stamped with who sent it.

    The entry's own fields are kept, but for those the broker sets (RESERVED_KEYS) and VictoriaLogs' own (`_...`).
    Its text is the first of MESSAGE_KEYS it has, and its level one of VictoriaLogs' (info if it has none it knows).
    """
    message = next((entry[k] for k in MESSAGE_KEYS if entry.get(k) not in (None, "")), "")
    level = str(entry.get("level", "info")).lower()
    level = LEVELS.get(level, level)
    return {
        **{k: v for k, v in entry.items() if k not in RESERVED_KEYS and not k.startswith("_")},
        "_time": at.isoformat(timespec="milliseconds"),
        "_msg": str(message),
        "level": level if level in KNOWN_LEVELS else "info",
        "service": service,
        "host": device_id,
        "device_id": device_id,
    }


def forward_metrics(lines: str) -> None:
    """Send InfluxDB line protocol to VictoriaMetrics, in the background."""
    _forward(
        os.environ.get("VICTORIA_METRICS_URL", METRICS_URL_DEFAULT),
        data=lines.encode(),
        headers={"Content-Type": "text/plain"},
    )


def forward_logs(records: Iterable[dict[str, Any]]) -> None:
    """Send log records (log_record's) to VictoriaLogs as JSON lines, in the background."""
    _forward(
        os.environ.get("VICTORIA_LOGS_URL", LOGS_URL_DEFAULT),
        data="\n".join(json.dumps(record) for record in records).encode(),
        headers={"Content-Type": "application/json"},
    )


def _forward(url: str, **request_kwargs: object) -> None:
    _executor.submit(_post, url, request_kwargs)


def _post(url: str, request_kwargs: dict[str, Any]) -> None:
    # Best-effort: a destination that's down or unhappy must never fail or slow a device's request.
    try:
        requests.post(url, timeout=FORWARD_TIMEOUT, **request_kwargs).raise_for_status()
    except requests.RequestException:
        logger.warning("could not forward to %s", url, exc_info=True)
