"""Identify the same possible send on both sides of the dispatch fence."""

from domain_kernel.shared.hashing import Hashing


def dispatch_identity(*, request_key: str, marker: str) -> str:
    """Expose an opaque attempt ID without publishing the random cleanup capability."""
    return Hashing.hash_json(value=("dispatch-attempt-v1", request_key, marker)).value
