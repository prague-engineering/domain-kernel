"""Independent typed, byte-length and ordering controls for discovery receipts."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from domain_kernel.discovery.application.codecs.execution_framing import ExecutionFraming

if TYPE_CHECKING:
    from domain_kernel.shared.json_value import JsonValue


@pytest.mark.parametrize(
    ("value", "encoded"),
    [
        (None, b"n00000000"),
        ("", b"s00000000"),
        (0, b"i000000010"),
        (False, b"b000000010"),
        ("č", b"s00000002\xc4\x8d"),
        (("a", "bc"), b"l00000015s00000001as00000002bc"),
        ({"z": 0, "a": None}, b"m00000027s00000001an00000000s00000001zi000000010"),
    ],
)
def test_framed_bytes(value: JsonValue, encoded: bytes) -> None:
    assert ExecutionFraming.encode(value=value) == b"DKEX1" + encoded


def test_only_map_iteration_order_is_irrelevant() -> None:
    encode = ExecutionFraming.encode
    assert encode(value={"a": 0, "b": False}) == encode(value={"b": False, "a": 0})
    pairs = (("a", "bc"), ("ab", "c"), ("bc", "a"))
    assert len({encode(value=item) for item in pairs}) == len(pairs)
