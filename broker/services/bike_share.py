"""A touchscreen's bike share: the position its bikes card and Bikes tab are around, as the store names it.

The broker subscribes each paired touchscreen with bike share on to `v1:sub:bikes` (routes/pages.py), and answers it
`v1:bikes:<position>` (getBikes, services/panels.py), both by member(), so the position subscribed and the key read
can't drift apart. A position says where someone lives: nothing here logs one.
"""

from countdown_api.models import TouchscreenBikes
from sqlalchemy import select

from broker.db import db
from broker.models import Device, DeviceConfig


def member(latitude: float, longitude: float) -> str:
    """Return a position as v1:sub:bikes has it: each degree rounded to 4 decimal places, joined by a comma.

    "40.7580,-73.9855": about 11 metres, so two touchscreens in one building share a member. A degree that rounds to
    zero is "0.0000", never "-0.0000", whichever side of it the position is.
    """
    return f"{_degree(latitude)},{_degree(longitude)}"


def _degree(value: float) -> str:
    # Adding 0.0 turns a negative zero into a positive one.
    return f"{round(value, 4) + 0.0:.4f}"


def position_member(bikes: TouchscreenBikes | None) -> str | None:
    """Return the member a touchscreen's bike share is around, or None while it's off or has no position yet."""
    if bikes is None or not bikes.enabled or bikes.position is None:
        return None
    return member(bikes.position.latitude, bikes.position.longitude)


def members() -> set[str]:
    """Return v1:sub:bikes: the positions the paired touchscreens with bike share on are around, by member()."""
    saved = db.session.scalars(
        select(DeviceConfig.bikes)
        .join(Device, Device.device_id == DeviceConfig.device_id)
        .where(
            Device.type == "touchscreen",
            Device.paired_at.is_not(None),
            Device.display_secret_hash.is_not(None),
            DeviceConfig.bikes.is_not(None),
        )
    )
    found = {position_member(TouchscreenBikes.model_validate(bikes)) for bikes in saved}
    return {position for position in found if position is not None}
