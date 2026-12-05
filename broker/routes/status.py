"""Read-only device list for monitoring, such as a Home Assistant RESTful sensor; changes stay with the admin CLI."""

from typing import TYPE_CHECKING, Literal

from flask import Blueprint, jsonify
from pydantic import BaseModel, RootModel
from sqlalchemy import func, select

from broker.api_docs import Response, spec
from broker.auth import require_status_token
from broker.db import db
from broker.models import Device

if TYPE_CHECKING:
    from datetime import datetime

    from flask.typing import ResponseReturnValue

bp = Blueprint("status", __name__, url_prefix="/api/status")


class Health(BaseModel):
    """The broker is up."""

    status: Literal["ok"]


class DeviceStatus(BaseModel):
    """A device as the status list has it: its name, and when it registered, paired and was last seen (ISO 8601)."""

    device_name: str | None
    created_at: str | None
    paired_at: str | None
    last_seen_at: str | None


class DeviceStatuses(RootModel[dict[str, DeviceStatus]]):
    """Every device, keyed by its id."""


def _timestamp(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@bp.get("/health")
@spec.validate(resp=Response(HTTP_200=Health))
def health() -> ResponseReturnValue:
    """Say the broker is up and its database is migrated and readable: the container's healthcheck.

    Open to anyone (it is under /api/status, which Caddy doesn't put behind the login), so it says nothing about the
    data. A missing table (the migration didn't come through) or an unreadable file makes it a 500.
    """
    db.session.scalar(select(func.count()).select_from(Device))
    return jsonify({"status": "ok"})


@bp.get("/devices")
@require_status_token
@spec.validate(resp=Response(HTTP_200=DeviceStatuses))
def devices() -> ResponseReturnValue:
    """List every device keyed by its id, so a sensor can pick one out with value_json["<device_id>"]."""
    all_devices = db.session.scalars(select(Device).order_by(Device.created_at)).all()
    return jsonify(
        {
            device.device_id: {
                "device_name": device.device_name,
                "created_at": _timestamp(device.created_at),
                "paired_at": _timestamp(device.paired_at),
                "last_seen_at": _timestamp(device.last_seen_at),
            }
            for device in all_devices
        }
    )
