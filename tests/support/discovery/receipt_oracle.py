"""An independent DKEX1 verifier for synthetic records. No SDK encoder or identity helper."""

from __future__ import annotations

import hmac
import sqlite3
from contextlib import closing
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from enum import StrEnum
from operator import attrgetter
from typing import TYPE_CHECKING, TypeGuard, final

from pydantic import TypeAdapter

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    import domain_kernel as dk

type Value = bool | str | int | float | tuple[Value, ...] | list[Value] | dict[str, Value] | None


def _sequence(item: object) -> TypeGuard[Sequence[object]]:
    return isinstance(item, (list, tuple))


def _read(field: Callable[[object], object], instance: object) -> object:
    """Perform a single dataclass field read before recursive shape checks."""
    return field(instance)


def wire(value: object) -> Value:
    """Independently project the public values used by the controlled statement corpus."""
    if isinstance(value, StrEnum):
        return {"enum": type(value).__name__, "value": value.value}
    if value is None or isinstance(value, (str, int, float)):
        return {"float": value.hex()} if isinstance(value, float) else value
    if isinstance(value, datetime):
        return {"time": value.isoformat()}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if _sequence(value):
        return tuple(wire(item) for item in value)
    assert is_dataclass(value)
    assert not isinstance(value, type)
    record: dict[str, Value] = {}
    for prop in fields(value):
        field = _read(attrgetter(prop.name), value)
        if field is None and (prop.name == "parser_options" or prop.metadata.get("omit_none")):
            continue
        record[prop.name] = wire(field)
    return {"record": type(value).__name__, "fields": record}


def framed(value: Value) -> bytes:
    """Encode the binary byte counts from the published table as eight ASCII hex digits."""
    match value:
        case None:
            tag, raw = "n", b""
        case bool(flag):
            tag, raw = "b", str(int(flag)).encode()
        case int(count):
            tag, raw = "i", str(count).encode()
        case float(number):
            tag, raw = "f", number.hex().encode()
        case str(text):
            tag, raw = "s", text.encode()
        case dict():
            tag = "m"
            raw = b"".join(framed(k) + framed(v) for k, v in sorted(value.items()))
        case _:
            tag, raw = "l", b"".join(framed(v) for v in value)
    return tag.encode() + len(raw).to_bytes(4).hex().encode() + raw


@final
class Oracle:
    """Verify synthetic inputs locally without exporting workspace keys or authorities."""

    def __init__(self, path: Path) -> None:
        """Open an existing fixture key in read-only mode."""
        key_path = path / ".domain-kernel/inference/receipt-key.sqlite3"
        with closing(sqlite3.connect(f"{key_path.as_uri()}?mode=ro", uri=True)) as db:
            self.version, self._secret = TypeAdapter(tuple[str, bytes]).validate_python(
                db.execute("SELECT version,secret FROM receipt_key WHERE id=1").fetchone(),
                strict=True,
            )

    def digest(self, purpose: str, payload: Value | bytes) -> str:
        """Compute the documented digest without SDK dependencies."""
        data = (
            framed(purpose) + b"x" + len(payload).to_bytes(4).hex().encode() + payload
            if isinstance(payload, bytes)
            else framed((purpose, payload))
        )
        return "hmac-sha256:" + hmac.new(self._secret, b"DKEX1" + data, "sha256").hexdigest()

    def compare(
        self,
        *,
        request: dk.ModelRequest,
        logical: dk.LogicalRequest,
        profile: Value,
        body: bytes | None,
        phase: str,
    ) -> None:
        """Check each logical field and the composed identity against the original observations."""
        assert logical.stage == request.provider_stage
        assert logical.stage_pass == phase
        instructions = self.digest("instructions", request.instructions)
        schema = self.digest("schema", request.response_schema_json)
        context = self.digest(
            "context",
            (
                request.context_json,
                request.approved_concept_aliases,
                request.approved_concept_pins,
                request.discovery_continuation,
                request.discovery_pending_concepts,
            ),
        )
        evidence = self.digest(
            "evidence",
            wire(tuple((part.text, part.evidence, part.is_table) for part in request.inputs)),
        )
        settings = self.digest(
            "output",
            (
                request.max_output_tokens,
                request.use_provider_output_limit,
                request.discovery_output_bytes,
            ),
        )
        provider = self.digest("profile", profile)
        assembled = None
        if body is not None:
            mapped = TypeAdapter(dict[str, Value]).validate_json(body)
            assembled = self.digest("assembled", mapped)
            assert all(
                send.assembled_instructions == self.digest("messages", mapped["messages"])
                for send in logical.attempts
            )
            assert all(
                send.assembled_schema == self.digest("response_format", mapped["response_format"])
                for send in logical.attempts
            )
        assert (
            logical.instructions,
            logical.schema,
            logical.context,
            logical.evidence,
            logical.output_settings,
            logical.provider_profile,
            logical.assembled,
        ) == (instructions, schema, context, evidence, settings, provider, assembled)
        assert logical.id == self.digest(
            "logical",
            (
                logical.invocation_id.value,
                logical.issuance,
                request.provider_stage,
                phase,
                instructions,
                schema,
                context,
                evidence,
                settings,
                provider,
                logical.policy,
                assembled,
            ),
        )
