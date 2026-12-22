"""Lightweight in-process background task runner replacing Celery + Redis
for the single-user desktop sidecar.

Uses separate bounded pools so heavy media renders (`heavy=True`) never starve
fast API/sync tasks (`heavy=False`).
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

_io_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="studio-io")
_render_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-render")


def enqueue(fn: Callable[..., Any], *args: Any, heavy: bool = False, **kwargs: Any) -> Future:
    """Submit a background task to the IO or heavy render executor inside the sidecar."""
    pool = _render_executor if heavy else _io_executor
    return pool.submit(fn, *args, **kwargs)


def pending_count() -> int:
    """Tasks queued but not started yet (each pool runs a few at a time)."""
    return sum(pool._work_queue.qsize() for pool in (_io_executor, _render_executor))


def shutdown_worker(wait: bool = False) -> None:
    """Shut down both background thread pools."""
    _io_executor.shutdown(wait=wait)
    _render_executor.shutdown(wait=wait)
