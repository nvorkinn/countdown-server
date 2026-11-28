"""The NRK provider: each touchscreen's podcasts, read from its owner's NRK account and written to the shared store.

    python -m broker.providers.nrk

It runs on providers/loop.py's loop, in the broker's full app (create_app), as renewing an NRK session writes the
new token to the database (services/nrk_session.py). For every device in `v1:sub:nrk` (a touchscreen with podcasts
on whose owner has NRK linked, as the broker writes it on every save) it reads, every INTERVAL_S:

- the owner's NRK favourites, keeping the podcasts, then the device's pinned shows that aren't among them;
- each show's title and square picture, and its newest MAX_EPISODES episodes, from NRK's catalogue (no login);
- the owner's progress on those episodes, in one call per show (the `progresses` link the episodes page has);

and writes them to `v1:podcasts:<device id>` (StoredPodcasts), with the contract's TTL. A cycle a config save started
(`v1:sub:changed`) only reads the devices that are new, whose owner or pins changed, or whose list is gone (linking
NRK again deletes it). A device whose owner's favourites or a show can't be read keeps what it had until its TTL; a
show NRK no longer has is left out. A session NRK refuses to renew is unlinked (nrk_session.access), and its devices'
lists deleted with it.

What's read in a cycle is shared by the devices it's read for: a show's catalogue by all of them, an owner's
favourites and progress by all of theirs.
"""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from countdown_api import keys as store_keys
from countdown_api.models import PodcastProgress, StoredPodcasts, TouchscreenConfig

from broker import create_app
from broker.clients import nrk
from broker.db import db
from broker.models import Device
from broker.providers import loop
from broker.providers.loop import ProviderLoop
from broker.services import nrk_session, podcasts, renderer_config

if TYPE_CHECKING:
    from collections.abc import Callable

    import redis
    from flask import Flask

# Every quarter of an hour: new episodes and progress made elsewhere show within one.
INTERVAL_S = 15 * 60
TTL_S = store_keys.PODCASTS_TTL_S


@dataclass(frozen=True)
class Wanted:
    """A device in `v1:sub:nrk`: its owner, whose NRK it reads, and the shows pinned to it."""

    device_id: str
    owner: str
    pinned: tuple[str, ...]


@dataclass
class _Cycle:
    """What one cycle has read, so the devices it's read for share it."""

    shows: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    unreadable: set[str] = field(default_factory=set)
    favourites: dict[str, list[str] | None] = field(default_factory=dict)
    progress: dict[tuple[str, str], dict[str, PodcastProgress] | None] = field(default_factory=dict)


class NrkProvider(ProviderLoop):
    """Reads every subscribed touchscreen's podcasts from NRK each cycle."""

    label = "NRK"

    def __init__(
        self,
        app: Flask,
        store: redis.Redis,
        *,
        interval_s: int = INTERVAL_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """See ProviderLoop."""
        super().__init__(app, store, clock)
        self._interval_s = interval_s
        # By device id: what it was last read for, so a nudge reads only the devices that changed.
        self._read_for: dict[str, Wanted] = {}

    def interval_s(self) -> float:
        """Return how far apart the ticks are: INTERVAL_S unless the tests say otherwise."""
        return self._interval_s

    def run_cycle(self) -> int:
        """Read every device that's due and write its podcasts; return how many keys were written."""
        device_ids = sorted(str(d) for d in self.store.smembers(store_keys.subscription(store_keys.NRK)))
        written = 0
        cycle = _Cycle()
        with self.app.app_context():
            try:
                wanted = self._wanted(device_ids)
                for gone in set(self._read_for) - {want.device_id for want in wanted}:
                    del self._read_for[gone]
                for want in wanted:
                    if self._stopping.is_set():
                        break
                    if self.nudged and self._unchanged(want):
                        continue
                    written += self._write(want, cycle)
            finally:
                # Short transactions: the web app writes to the same SQLite file, and the reads take a while.
                db.session.remove()
        self.logger.debug("NRK: wrote %d keys for %d devices", written, len(wanted))
        return written

    def _unchanged(self, want: Wanted) -> bool:
        """Whether the device's list was last read for what it wants now, and is still stored.

        A re-link (or an unlink and link again) deletes the list without changing what the device wants.
        """
        stored = bool(self.store.exists(store_keys.podcasts(want.device_id)))
        return stored and self._read_for.get(want.device_id) == want

    def _wanted(self, device_ids: list[str]) -> list[Wanted]:
        """Return the subscribed devices that are touchscreens with podcasts on and an owner with NRK linked."""
        linked = nrk_session.owners()
        wanted = []
        for device_id in device_ids:
            device = db.session.get(Device, device_id)
            if device is None or device.config is None or device.owner not in linked:
                continue
            config = renderer_config.build(device.config, pairing_code=None)
            if not isinstance(config, TouchscreenConfig) or (config.podcasts and not config.podcasts.enabled):
                continue
            wanted.append(Wanted(device_id, device.owner, tuple(podcasts.pinned(config))))
        return wanted

    def _write(self, want: Wanted, cycle: _Cycle) -> int:
        """Read the device's podcasts and write them; return how many keys were written (0 when they can't be read)."""
        try:
            shows = self._shows(want, cycle)
        except nrk_session.NotLinkedError:
            # Unlinked: its list went with the session.
            return 0
        if shows is None:
            return 0
        now = datetime.fromtimestamp(self.clock(), UTC)
        value = StoredPodcasts.model_validate({"fetched_at": now.isoformat(), "shows": shows})
        self.store.set(store_keys.podcasts(want.device_id), value.model_dump_json(), ex=TTL_S)
        self._read_for[want.device_id] = want
        return 1

    def _shows(self, want: Wanted, cycle: _Cycle) -> list[dict[str, Any]] | None:
        """Return the device's shows, in order, with the owner's progress; None when NRK couldn't be read for them."""
        if want.owner not in cycle.favourites:
            try:
                cycle.favourites[want.owner] = nrk_session.call(want.owner, nrk.favourites)
            except nrk.NrkError as error:
                self.logger.warning("NRK: couldn't read an owner's favourites: %s", error)
                cycle.favourites[want.owner] = None
        answer = cycle.favourites[want.owner]
        if answer is None:
            return None
        favourites = podcasts.favourite_podcasts(answer)
        listed = [(podcast_id, False) for podcast_id in favourites]
        listed += [(podcast_id, True) for podcast_id in want.pinned if podcast_id not in favourites]
        shows = []
        for podcast_id, pinned in listed:
            if podcast_id in cycle.unreadable:
                return None
            try:
                show = self._show(podcast_id, cycle)
            except nrk.NrkError as error:
                self.logger.warning("NRK: couldn't read show %s: %s", podcast_id, error)
                cycle.unreadable.add(podcast_id)
                return None
            if show is None:
                continue
            progress = self._progress(want.owner, podcast_id, show, cycle)
            if progress is None:
                return None
            shows.append(podcasts.with_progress({**show["show"], "pinned": pinned}, progress))
        return shows

    def _show(self, podcast_id: str, cycle: _Cycle) -> dict[str, Any] | None:
        """Return the show's catalogue (its PodcastShow and the episodes page's progresses link); None for none.

        Raises clients.nrk.NrkError when NRK can't be asked.
        """
        if podcast_id not in cycle.shows:
            try:
                episodes = nrk.episodes(podcast_id, podcasts.MAX_EPISODES)
                show = podcasts.show_of(podcast_id, nrk.podcast(podcast_id), episodes, pinned=False)
                cycle.shows[podcast_id] = {"show": show, "progresses": podcasts.progresses_link(episodes)}
            except nrk.NotFoundError:
                self.logger.info("NRK: has no show %s; leaving it out", podcast_id)
                cycle.shows[podcast_id] = None
        return cycle.shows[podcast_id]

    def _progress(
        self, owner: str, podcast_id: str, show: dict[str, Any], cycle: _Cycle
    ) -> dict[str, PodcastProgress] | None:
        """Return the owner's progress on the show's episodes, by episode id; None when NRK couldn't be asked."""
        key = (owner, podcast_id)
        if key not in cycle.progress:
            href = show["progresses"]
            episode_ids = [episode["id"] for episode in show["show"]["episodes"]]
            answer = None
            try:
                if href and episode_ids:
                    answer = nrk_session.call(owner, lambda token, user_id: nrk.progresses(token, user_id, href))
            except nrk.NotFoundError:
                answer = None
            except nrk.NrkError as error:
                self.logger.warning("NRK: couldn't read an owner's progress on %s: %s", podcast_id, error)
                cycle.progress[key] = None
                return None
            cycle.progress[key] = podcasts.progress_by_episode(answer, episode_ids)
        return cycle.progress[key]


def main() -> None:
    """Run the provider until SIGINT or SIGTERM, in the broker's full app: it writes renewed NRK tokens."""
    loop.serve(NrkProvider, create_app)


if __name__ == "__main__":
    main()
