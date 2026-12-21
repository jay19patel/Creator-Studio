"""Reusable pagination helper for local-DB API endpoints."""

from __future__ import annotations

from typing import Any, TypeVar

T = TypeVar("T")


def paginate_items(items: list[T], page: int = 1, page_size: int = 10, max_page_size: int = 100) -> dict[str, Any]:
    """Slice a list into a deterministic page envelope with metadata."""
    safe_page_size = max(1, min(int(page_size), max_page_size))
    total = len(items)
    total_pages = max(1, (total + safe_page_size - 1) // safe_page_size)
    safe_page = max(1, min(int(page), total_pages))
    start = (safe_page - 1) * safe_page_size
    end = start + safe_page_size
    return {
        "items": items[start:end],
        "page": safe_page,
        "page_size": safe_page_size,
        "total": total,
        "total_pages": total_pages,
        "has_prev": safe_page > 1,
        "has_next": safe_page < total_pages,
    }
