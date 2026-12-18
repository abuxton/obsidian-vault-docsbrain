"""Adapters turn one kind of docs source into pages and navigation."""

from __future__ import annotations

from .base import Adapter


def get_adapter(name: str) -> type[Adapter]:
    if name == "snooty":
        from .snooty import SnootyAdapter

        return SnootyAdapter
    raise SystemExit(f"Unknown adapter {name!r}. Known: snooty")
