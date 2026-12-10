"""fakeredis that knows the render queue's enqueue script, for the tests and the local servers (scripts/dev_server.py).

fakeredis only runs Lua with lupa, which has no wheel for this Python on CI's runners and takes minutes to build there.
So here the store contract's enqueue script (countdown_api.scripts.ENQUEUE, which broker/services/render_jobs.py runs)
is a stand-in in Python: the same SET NX PX and LPUSH. tests/services/test_render_jobs.py runs the script's tests
against this and against a real redis-server, so the two are held to the same answers.
"""

from typing import Any

import fakeredis
from countdown_api import scripts
from redis.client import Pipeline


class FakeStore(fakeredis.FakeRedis):
    """A fakeredis client whose `register_script` takes the enqueue script (and no other)."""

    def register_script(self, script: Any) -> Any:
        """Return the stand-in for the enqueue script, called as redis-py's Script is."""
        if script != scripts.ENQUEUE.source:
            msg = "only the render queue's enqueue script has a stand-in"
            raise NotImplementedError(msg)
        return _Enqueue(self)

    def pipeline(self, transaction: bool = True, shard_hint: Any = None) -> _Pipeline:  # noqa: FBT001, FBT002 -- redis-py's signature
        """Return a pipeline the enqueue script can be queued in."""
        return _Pipeline(self, transaction, shard_hint)


class _Pipeline(Pipeline):
    """A pipeline that finishes its enqueue calls when it runs: the LPUSH of each whose SET NX set the flag.

    The LPUSHes follow the pipeline's other commands rather than sitting among them, which nothing here can tell apart.
    """

    def __init__(self, store: FakeStore, transaction: bool, shard_hint: Any):  # noqa: FBT001 -- redis-py's signature
        super().__init__(store.connection_pool, store.response_callbacks, transaction, shard_hint)
        self._store = store
        # Where in the pipeline each enqueue's SET NX is, with the jobs list and the device id it pushes.
        self._enqueues: dict[int, tuple[str, str]] = {}

    def enqueue(self, queued: str, jobs: str, device_id: str, now_ms: str, ttl_ms: int) -> None:
        """Queue the script's SET NX, and note the LPUSH that follows if it sets the flag."""
        self._enqueues[len(self)] = (jobs, device_id)
        self.set(queued, now_ms, nx=True, px=ttl_ms)

    def execute(self, raise_on_error: bool = True) -> list[Any]:  # noqa: FBT001, FBT002 -- redis-py's signature
        """Run the pipeline; each enqueue's answer is the script's: 1 if it queued the screen, 0 if not."""
        enqueues, self._enqueues = self._enqueues, {}
        results = super().execute(raise_on_error)
        for index, (jobs, device_id) in enqueues.items():
            results[index] = _push_if_set(self._store, results[index], jobs, device_id)
        return results


class _Enqueue:
    """The enqueue script on a FakeStore or in its pipeline. KEYS: queued, jobs. ARGV: the device id, the flag's TTL."""

    def __init__(self, store: FakeStore):
        self._store = store

    def __call__(self, keys: list[str], args: list[Any], client: Any = None) -> Any:
        queued, jobs = keys
        device_id, ttl_ms = args
        # As the script: Redis's clock, in Unix ms.
        seconds, microseconds = self._store.time()
        now_ms = f"{seconds}{microseconds // 1000:03d}"
        if isinstance(client, _Pipeline):
            client.enqueue(queued, jobs, device_id, now_ms, ttl_ms)
            return client
        return _push_if_set(self._store, self._store.set(queued, now_ms, nx=True, px=ttl_ms), jobs, device_id)


def _push_if_set(store: FakeStore, was_set: Any, jobs: str, device_id: str) -> int:
    """Finish the script after its SET NX: LPUSH the device id if that set the flag; return the script's answer."""
    if not was_set:
        return 0
    store.lpush(jobs, device_id)
    return 1
