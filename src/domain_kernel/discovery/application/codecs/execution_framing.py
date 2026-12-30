"""Canonical byte framing for discovery receipts."""

from __future__ import annotations

from math import isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.shared.json_value import JsonValue


class ExecutionFraming:
    """Version and frame discovery inputs independently of private record layout."""

    @classmethod
    def encode(cls, *, value: JsonValue) -> bytes:
        """Prefix one complete typed frame with the discovery format version."""
        return b"DKEX1" + cls._field(value)

    @staticmethod
    def _frame(tag: bytes, content: bytes) -> bytes:
        """Count bytes, including the complete frames of nested values."""
        if len(content) >= 1 << 32:
            raise ValueError("Reduce the size of the discovery input.")
        return tag + b"%08x" % len(content) + content

    @classmethod
    def _field(cls, value: JsonValue) -> bytes:
        """Keep null, boolean, integer, finite float, string, map and sequence disjoint."""
        if value is None:
            return cls._frame(b"n", b"")
        if isinstance(value, bool):
            return cls._frame(b"b", b"1" if value else b"0")
        if isinstance(value, int):
            return cls._frame(b"i", str(value).encode("ascii"))
        if isinstance(value, float):
            if not isfinite(value):
                raise ValueError("Use finite discovery settings.")
            return cls._frame(b"f", value.hex().encode("ascii"))
        if isinstance(value, str):
            return cls._frame(b"s", value.encode("utf-8"))
        return cls._collection(value)

    @classmethod
    def _collection(cls, value: JsonValue) -> bytes:
        """Sort only map keys and preserve sequence order."""
        if isinstance(value, dict):
            return cls._frame(
                b"m", b"".join(cls._field(k) + cls._field(value[k]) for k in sorted(value))
            )
        if isinstance(value, (list, tuple)):
            return cls._frame(b"l", b"".join(cls._field(item) for item in value))
        raise TypeError("Use JSON data to frame an execution value.")
