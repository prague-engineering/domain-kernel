"""Keep the receipt key outside the workspace records and transport contracts."""

from __future__ import annotations

import hmac
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.codecs.execution_framing import ExecutionFraming

if TYPE_CHECKING:
    from domain_kernel.shared.json_value import JsonValue


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionKey:
    """Separate the protected digest from its public, opaque key version."""

    version: str
    secret: bytes = field(repr=False)

    def fingerprint(self, purpose: str, value: JsonValue) -> str:
        """Separate uses even when two observed inputs have identical bytes."""
        content = ExecutionFraming.encode(value=(purpose, value))
        return self._digest(content)

    def body(self, purpose: str, content: bytes) -> str:
        """Bind exact bytes after adapter transformation, including whitespace."""
        return self._digest(
            ExecutionFraming.encode(value=purpose) + b"x" + b"%08x" % len(content) + content
        )

    def _digest(self, content: bytes) -> str:
        """Compute a keyed, nonreversible public comparison value."""
        return "hmac-sha256:" + hmac.digest(self.secret, content, "sha256").hex()
