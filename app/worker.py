"""Lightweight in-process background task runner replacing Celery + Redis
for the single-user desktop sidecar. Tasks execute on a bounded thread pool
and persist their status to the BackgroundJob table via app.jobs.track_job.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="studio-worker")


def enqueue(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
    """Submit a background task to run asynchronously inside the sidecar."""
    return _executor.submit(fn, *args, **kwargs)


def shutdown_worker(wait: bool = False) -> None:
    _executor.shutdown(wait=wait)
