"""Preserve constructor choices independently of resolved gateway values."""

from __future__ import annotations

from typing import Self


class GatewayOptions:
    """Capture only names before generated keyword-only constructors apply defaults."""

    _supplied: frozenset[str] = frozenset()

    def __new__(cls, **options: object) -> Self:
        """Keep provenance outside dataclass fields, equality and checkpoint identities."""
        instance = super().__new__(cls)
        object.__setattr__(instance, "_supplied", frozenset(options))
        return instance
