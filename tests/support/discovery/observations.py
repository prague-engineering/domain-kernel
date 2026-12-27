"""JUnit observations for synthetic installed-package journeys."""

from __future__ import annotations

import json
from hashlib import sha256
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    import pytest


@final
class Observations:
    """Record named subcases and compact measurements without private request bodies."""

    def __init__(self, *, item: pytest.Item) -> None:
        """Write observations to the active test case."""
        self._item = item

    def __call__(self, name: str) -> None:
        """Mark one asserted subcase complete."""
        self._item.user_properties.append(("observed." + name, "PASSED"))

    def measure(self, name: str, **values: object) -> None:
        """Retain a snapshot of decisions and observed calls."""
        self._item.user_properties.append(("measured." + name, json.dumps(values, sort_keys=True)))

    def checkpoint(
        self, *, before: dict[str, bytes | None], after: dict[str, bytes | None], **values: object
    ) -> None:
        """Compare every byte and publish only aggregate digests."""

        def digest(files: dict[str, bytes | None]) -> str:
            manifest = {
                name: sha256(data).hexdigest() if data is not None else None
                for name, data in files.items()
            }
            return sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()

        self.measure("checkpoint", before=digest(before), after=digest(after), **values)
        assert before == after
