"""Discovery stage checkpoints."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from pydantic import ValidationError

from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.infrastructure.checkpoint.checkpoint import Checkpoint
from domain_kernel.discovery.infrastructure.checkpoints import Checkpoints
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from pathlib import Path


_SHA256_HEX_LENGTH = 64
_IDENTITY_MISMATCH = "Checkpoint identity mismatch. Restore the matching checkpoint."


@final
class StageCheckpoints:
    """Resume a graph only against the same scope, revision and processing intent."""

    def __init__(self, *, directory: Path, key: str) -> None:
        """Select a private content-addressed object store and run pointer."""
        self._directory = directory
        self._key = key
        self._pointer = directory / key

    def save(self, *, checkpoint: Checkpoint) -> None:
        """Publish state before advancing its pointer."""
        self._require_match(checkpoint)
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = checkpoint.model_dump_json().encode()
        digest = Hashing.hash_bytes(content=payload).value.removeprefix("sha256:")
        Checkpoints.write_private(path=self._directory / "objects" / digest, payload=payload)
        Checkpoints.write_private(path=self._pointer, payload=digest.encode())

    def load(self, *, allow_read: bool = True) -> Checkpoint | None:
        """Verify the complete object before restoring decisions or skipping any work."""
        try:
            pointer = self._pointer.read_bytes()
        except FileNotFoundError:
            return None

        # A first capture needs permission to write. An existing reference cannot be
        # treated as a miss when the caller lacks permission for its stored object.
        if not allow_read:
            raise ReplayUnavailableError(
                message="Authorize access to the private discovery checkpoint."
            )

        if len(pointer) != _SHA256_HEX_LENGTH or any(c not in b"0123456789abcdef" for c in pointer):
            raise InferenceError(
                message="Damaged checkpoint pointer. Restore the verified pointer."
            )

        digest = pointer.decode("ascii")
        try:
            payload = (self._directory / "objects" / digest).read_bytes()
        except FileNotFoundError:
            raise InferenceError(
                message="Checkpoint object is missing. Restore the exact referenced object."
            ) from None
        if Hashing.hash_bytes(content=payload).value != f"sha256:{digest}":
            raise InferenceError(
                message="Checkpoint integrity failure. Restore the verified bytes."
            )

        try:
            saved = Checkpoint.model_validate_json(payload)
        except ValidationError as error:
            fields = {
                entry["loc"]: entry["type"]
                for entry in error.errors(include_input=False, include_context=False)
            }
            if fields.get(("stage",)) == "missing":
                raise InferenceError(
                    message="Required stage missing. Restore a complete supported checkpoint."
                ) from None
            if ("stage",) in fields:
                raise InferenceError(
                    message="Unsupported stage. Use a compatible reader or checkpoint."
                ) from None
            if ("request_key",) in fields:
                raise InferenceError(message=_IDENTITY_MISMATCH) from None
            raise InferenceError(
                message="Invalid checkpoint data. Restore a complete supported checkpoint."
            ) from None
        self._require_match(saved)
        return saved

    def _require_match(self, checkpoint: Checkpoint) -> None:
        """Refuse a snapshot from any other run, including a valid transposed object."""
        if checkpoint.request_key != self._key:
            raise InferenceError(message=_IDENTITY_MISMATCH)
