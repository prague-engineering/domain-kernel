"""Create-only local storage for host-selected evaluation artifacts."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation


@dataclass(frozen=True, slots=True, kw_only=True)
class EvaluationFiles:
    """Store private and public artifacts in separate host-controlled directories."""

    directory: Path

    def _path(self, *, digest: ContentHash) -> Path:
        RuntimeTypeValidation.require_exact(
            value=digest, expected=ContentHash, field="Artifact digest"
        )
        return self.directory / digest.value.removeprefix("sha256:")

    def write(self, *, payload: bytes, digest: ContentHash) -> None:
        """Publish a complete file atomically, accepting identical retries only."""
        target = self._path(digest=digest)
        if type(payload) is not bytes or Hashing.hash_bytes(content=payload) != digest:
            raise ValueError("Artifact digest mismatch")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.directory, delete_on_close=False) as pending:
            _ = pending.write(payload)
            pending.close()
            try:
                target.hardlink_to(pending.name)
            except FileExistsError:
                if target.is_symlink() or target.read_bytes() != payload:
                    raise FileExistsError("Occupied evaluation identity") from None

    def read(self, *, digest: ContentHash) -> bytes:
        """Check the requested identity again on every read."""
        target = self._path(digest=digest)
        if target.is_symlink():
            raise ValueError("Expected an evaluation file")
        payload = target.read_bytes()
        if Hashing.hash_bytes(content=payload) != digest:
            raise ValueError("Stored artifact digest mismatch")
        return payload
