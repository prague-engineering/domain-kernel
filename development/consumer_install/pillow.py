"""Temporary file-level age authorization under #168, amendment 8304494148."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

CUTOFF: Final = "2027-01-02T09:49:29.431Z"  # uv truncates upload times to milliseconds.
PROFILES: Final = frozenset(
    {
        "documents",
        "documents-specialty",
        "documents+documents-specialty",
        "documents+documents-media",
        "documents+inference",
        "combined",
    }
)
# PyPI 13.1.0, checked 2027-01-02 10:28:21 UTC. All 61 locked files were non-yanked.
APPROVED: Final = frozenset(
    (name, digest, datetime.fromisoformat(upload))
    for name, digest, upload in (
        line.split()
        for line in Path(__file__).with_name("pillow-13.1.0.txt").read_text().splitlines()
    )
)
_LAST: Final = max(upload for _, _, upload in APPROVED) + timedelta(days=7)
STOP: Final = datetime(2027, 1, 9, 9, 50, tzinfo=UTC)


def cutoff(*, profile: str, started: datetime) -> bool:
    """Drop the installer argument as soon as the last approved file ages in."""
    return profile in PROFILES and min(t for _, _, t in APPROVED) <= started < min(_LAST, STOP)
