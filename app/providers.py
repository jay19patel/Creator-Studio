"""Ordered provider fallback: try provider 1, on failure provider 2, and log which one ran.

Used for every AI call (text in app/llm.py, narration in app/studio_engine/narrator.py,
images in app/studio_engine/images.py) so each degrades to a free local option.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from app.job_control import JobCancelled

logger = logging.getLogger(__name__)


class ProviderChainError(RuntimeError):
    """Every provider in the chain failed (or the chain was empty)."""


def run_chain(kind: str, attempts: list[tuple[str, Callable[[], Any]]]) -> tuple[Any, str]:
    """Return `(result, provider_name)` from the first attempt that doesn't raise."""
    failures: list[str] = []
    for name, fn in attempts:
        try:
            result = fn()
        except JobCancelled:
            raise  # the user stopped the job: the next provider must not start
        except Exception as exc:
            failures.append(f"{name}: {str(exc)[:200]}")
            logger.warning("provider_failed", extra={"kind": kind, "provider": name}, exc_info=True)
            continue
        logger.info("provider_ran", extra={"kind": kind, "provider": name, "fallbacks_skipped": len(failures)})
        return result, name
    raise ProviderChainError(f"No {kind} provider worked. " + " | ".join(failures or ["none configured"]))
