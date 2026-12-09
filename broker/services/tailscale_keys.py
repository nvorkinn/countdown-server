"""Which Tailscale auth key each touchscreen was last handed, so the next one takes its place (routes/devices.py).

A touchscreen has at most one key that works: before it is handed a new one, the one before is revoked. Only the key's
id is kept, which is no secret, and only for as long as the key lasts.

State lives in memory, so it's per process and is lost on restart, when a key not yet used simply runs out, minutes
later. That fits the single gunicorn worker the broker runs with; several workers would each keep their own.
"""

import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


class LiveKeys:
    """The id of each device's last key, until the key runs out."""

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic) -> None:
        """Keep each id for `ttl` seconds, as told by `clock`."""
        self._ttl = ttl
        self._clock = clock
        self._keys: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def take(self, device_id: str) -> str | None:
        """Forget the device's key and return its id, or None when it has none that could still work."""
        with self._lock:
            return self._live(self._keys.pop(device_id, None))

    def remember(self, device_id: str, key_id: str) -> str | None:
        """Keep `key_id` as the device's key, and return the id of one it had meanwhile, which is to be revoked.

        Two requests at once both take the old key and both make a new one; the second to get here is told of the
        first's, so one key is left.
        """
        with self._lock:
            now = self._clock()
            self._keys = {device: kept for device, kept in self._keys.items() if kept[1] > now}
            displaced = self._live(self._keys.get(device_id))
            self._keys[device_id] = (key_id, now + self._ttl)
            return displaced

    def _live(self, kept: tuple[str, float] | None) -> str | None:
        return kept[0] if kept is not None and kept[1] > self._clock() else None
