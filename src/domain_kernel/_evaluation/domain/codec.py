"""Canonical evaluation records using the SDK's closed portable wire shapes."""

from collections.abc import Callable, Sequence
from typing import Self

from domain_kernel.modeling.domain.bundle_shapes import parse_wire_record, wire_shape
from domain_kernel.modeling.domain.errors.wire_shape_error import WireShapeError
from domain_kernel.modeling.domain.portable_json import read_portable_object, require_portable_depth
from domain_kernel.shared.canonical_json import CanonicalJson
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.json_value import JsonValue
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation

_MAX_BYTES = 16 * 1024 * 1024


def check(*, record: object) -> JsonValue:
    """Check exact nominal and scalar types before using a constructed value."""
    try:
        return wire_shape(hint=type(record)).render(record)
    except WireShapeError:
        message = f"Invalid {type(record).__name__} fields or version"
        raise ValueError(message) from None


def canonical(*, record: object) -> bytes:
    """Apply identical bounds on production and reopening."""
    document = check(record=record)
    require_portable_depth(document=document, resource="evaluation", max_depth=64)
    encoded = CanonicalJson.encode(value=document)
    if len(encoded) > _MAX_BYTES:
        raise ValueError("Evaluation artifact exceeds 16 MiB")
    return encoded


def unique[T](
    *, items: Sequence[T], kind: type[T], key: Callable[[T], str], ordered: bool = False
) -> tuple[T, ...]:
    """Freeze a collection, rejecting repeated identities even when values agree."""
    values = SequenceValidation.snapshot_sequence(items=items, item_type=kind, field=kind.__name__)
    if len({key(value) for value in values}) != len(values):
        message = f"Duplicate {kind.__name__} identity"
        raise ValueError(message)
    return values if ordered else tuple(sorted(values, key=key))


def texts(*, items: Sequence[str]) -> tuple[str, ...]:
    """Freeze an unordered collection of distinct, nonblank declarations."""
    values = unique(items=items, kind=str, key=lambda value: value)
    for value in values:
        TextValidation.require_text(value=value, field="Declaration")
    return values


class Artifact:
    """A closed, immutable, independently addressable record."""

    __slots__: tuple[()] = ()

    def serialize(self) -> bytes:
        """Return the exact bytes used for identity."""
        return canonical(record=self)

    @property
    def digest(self) -> ContentHash:
        """Identify this artifact independently of its location."""
        return Hashing.hash_bytes(content=self.serialize())

    @classmethod
    def deserialize(cls, *, payload: bytes, expected_hash: ContentHash | None = None) -> Self:
        """Verify supplied bytes and refuse unknown fields, versions and noncanonical input."""
        document = read_portable_object(
            payload=payload,
            expected_hash=expected_hash,
            max_bytes=_MAX_BYTES,
            resource="evaluation",
        )
        try:
            value = parse_wire_record(document=document, record=cls)
        except WireShapeError:
            message = f"Invalid {cls.__name__} fields or version"
            raise ValueError(message) from None
        if value.serialize() != payload:
            raise ValueError("Use canonical evaluation bytes")
        return value
