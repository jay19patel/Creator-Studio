"""Cancel, pause and resume for running background jobs.

Threads can't be killed, so control is cooperative. Long work goes through `run_process`
(FFmpeg, yt-dlp, HyperFrames), which can kill or freeze the child outright, and `checkpoint()`
is called between steps. An AI request or a Whisper pass that is already running finishes
before a cancel or pause takes effect.

`app/jobs.py::track_job` registers each job here. Jobs started inside another job (the pipeline
calling a render task) share the outer job's control, so one click stops the whole chain.
"""

from __future__ import annotations

import contextvars
import os
import signal
import subprocess
import threading
import time
from typing import Sequence


class JobCancelled(Exception):
    """Raised inside a job at the next checkpoint after the user cancelled it."""


class JobControl:
    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self._running = threading.Event()  # set = may run, clear = paused
        self._running.set()
        self.procs: set[subprocess.Popen] = set()
        self.job_ids: set[int] = set()
        self.lock = threading.Lock()
        self.progress: float | None = None  # 0-100, only ever moves forward
        self.step = ""
        self.span = (0.0, 100.0)
        self.span_started = 0.0
        self.span_expected: float | None = None  # seconds a silent step usually takes, to move the bar meanwhile

    @property
    def paused(self) -> bool:
        return not self._running.is_set()


_controls: dict[int, JobControl] = {}
_children: set[subprocess.Popen] = set()  # every running child, also those started outside a job
_current: contextvars.ContextVar[JobControl | None] = contextvars.ContextVar("job_control", default=None)


def attach(job_id: int) -> tuple[JobControl, contextvars.Token]:
    ctl = _current.get() or JobControl()
    ctl.job_ids.add(job_id)
    _controls[job_id] = ctl
    return ctl, _current.set(ctl)


def detach(job_id: int, token: contextvars.Token) -> None:
    _controls.pop(job_id, None)
    _current.reset(token)


def is_active(job_id: int) -> bool:
    return job_id in _controls


def report(progress: float | None = None, step: str | None = None) -> None:
    """Record how far the current job is (shown in the activity dock). No-op outside a job."""
    ctl = _current.get()
    if ctl is None:
        return
    if progress is not None:
        ctl.progress = max(ctl.progress or 0.0, min(100.0, float(progress)))
    if step:
        ctl.step = step


def span(start: float, end: float, step: str, expected_s: float | None = None) -> None:
    """Enter a step that covers `start`..`end` percent of the job; `fraction()` moves inside it.
    For a step that can't report its own progress (one long subprocess), `expected_s` lets the bar
    creep forward with time, up to 95% of the step, instead of sitting still."""
    ctl = _current.get()
    if ctl is not None:
        ctl.span, ctl.span_started, ctl.span_expected = (start, end), time.monotonic(), expected_s
    report(start, step)


def fraction(done: float, step: str | None = None) -> None:
    ctl = _current.get()
    if ctl is not None:
        a, b = ctl.span
        report(a + (b - a) * max(0.0, min(1.0, done)), step)


def snapshot(job_id: int) -> dict | None:
    ctl = _controls.get(job_id)
    if ctl is None:
        return None
    progress = ctl.progress
    if ctl.span_expected and progress is not None and not ctl.paused:
        a, b = ctl.span
        progress = max(progress, a + (b - a) * min(0.95, (time.monotonic() - ctl.span_started) / ctl.span_expected))
    return {"progress": progress, "step": ctl.step, "job_ids": sorted(ctl.job_ids), "paused": ctl.paused}


def checkpoint() -> None:
    """Call between steps: raises if the job was cancelled, blocks while it is paused."""
    ctl = _current.get()
    if ctl is None:
        return
    while True:
        if ctl.cancelled.is_set():  # checked first on every pass: cancel() also wakes a paused job
            raise JobCancelled("Cancelled by you.")
        if ctl._running.is_set():
            return
        ctl._running.wait(0.5)


def _signal(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)  # children too (HyperFrames spawns Chrome)
    except (ProcessLookupError, PermissionError):
        pass


def kill_children() -> None:
    """Stop every running child when the app closes. They run in their own process groups, so stopping ours
    does not reach them and FFmpeg or Chrome would keep working for minutes."""
    for proc in list(_children):
        _signal(proc, signal.SIGKILL)


def cancel(job_id: int) -> bool:
    ctl = _controls.get(job_id)
    if ctl is None:
        return False
    ctl.cancelled.set()
    ctl._running.set()  # wake a paused job so it can stop
    with ctl.lock:
        for proc in list(ctl.procs):
            _signal(proc, signal.SIGKILL)
    return True


def pause(job_id: int) -> bool:
    ctl = _controls.get(job_id)
    if ctl is None:
        return False
    ctl._running.clear()
    with ctl.lock:
        for proc in list(ctl.procs):
            _signal(proc, signal.SIGSTOP)
    return True


def resume(job_id: int) -> bool:
    ctl = _controls.get(job_id)
    if ctl is None:
        return False
    with ctl.lock:
        for proc in list(ctl.procs):
            _signal(proc, signal.SIGCONT)
    ctl._running.set()
    return True


def run_process(
    cmd: Sequence[str], *, timeout: float = 900, cwd=None, env=None, text: bool = True
) -> subprocess.CompletedProcess:
    """`subprocess.run(capture_output=True)` that the current job can cancel or pause.

    The timeout counts only time spent running, not paused. A timeout kills the whole process
    group and raises `subprocess.TimeoutExpired`, as `subprocess.run` does.
    """
    ctl = _current.get() or JobControl()  # outside a job: still kills the group on timeout
    checkpoint()
    proc = subprocess.Popen(
        list(cmd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text, cwd=cwd, env=env, start_new_session=True
    )
    _children.add(proc)
    with ctl.lock:
        ctl.procs.add(proc)
    if ctl.paused:  # paused between the checkpoint and the launch
        _signal(proc, signal.SIGSTOP)
    ran = 0.0
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=1)
                break
            except subprocess.TimeoutExpired:
                if ctl.cancelled.is_set():
                    _signal(proc, signal.SIGKILL)
                    proc.communicate()
                    raise JobCancelled("Cancelled by you.") from None
                if not ctl.paused:
                    ran += 1
                    if ran >= timeout:
                        _signal(proc, signal.SIGKILL)
                        proc.communicate()
                        raise subprocess.TimeoutExpired(list(cmd), timeout) from None
    finally:
        _children.discard(proc)
        with ctl.lock:
            ctl.procs.discard(proc)
    if ctl.cancelled.is_set():  # killed by cancel() while communicate() was returning
        raise JobCancelled("Cancelled by you.")
    return subprocess.CompletedProcess(list(cmd), proc.returncode, out, err)
