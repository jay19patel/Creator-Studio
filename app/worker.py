"""Lightweight in-process background task runner replacing Celery + Redis
for the single-user desktop sidecar.

Uses separate bounded pools so heavy media renders (`heavy=True`) never starve
fast API/sync tasks (`heavy=False`).
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

_io_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="studio-io")
_render_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-render")
_queued: dict[tuple, Future] = {}  # submitted but not started yet
_queue_lock = threading.Lock()


def enqueue(fn: Callable[..., Any], *args: Any, heavy: bool = False, **kwargs: Any) -> Future:
    """Submit a background task to the IO or heavy render executor inside the sidecar.

    An identical call that is still waiting is reused: it will read the latest data when it starts, so a
    second copy (the scheduler ticking every 30 s, a double click) would only repeat the work."""
    key = (fn, args, tuple(sorted(kwargs.items())))

    def run() -> Any:
        with _queue_lock:
            _queued.pop(key, None)
        return fn(*args, **kwargs)

    with _queue_lock:
        if key not in _queued:
            _queued[key] = (_render_executor if heavy else _io_executor).submit(run)
        return _queued[key]


def pending_count() -> int:
    """Tasks queued but not started yet (each pool runs a few at a time)."""
    return sum(pool._work_queue.qsize() for pool in (_io_executor, _render_executor))


def shutdown_worker(wait: bool = False) -> None:
    """Shut down both background thread pools."""
    _io_executor.shutdown(wait=wait)
    _render_executor.shutdown(wait=wait)
