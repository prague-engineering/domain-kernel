"""Independent byte and identity oracles for the synthetic orders-07 case."""

from hashlib import sha256
from typing import Final

from domain_kernel import ContentHash
from tests.support.repository_root import REPOSITORY_ROOT

_VECTORS: Final = REPOSITORY_ROOT / "tests/unit/evaluation/vectors"


def vector(name: str) -> bytes:
    """Strip the fixture file's single trailing newline outside the canonical document."""
    return (_VECTORS / f"{name}.json").read_bytes().removesuffix(b"\n")


def digest(content: bytes) -> ContentHash:
    """Compute an independent hash without the SDK encoder."""
    return ContentHash(value="sha256:" + sha256(content).hexdigest())
