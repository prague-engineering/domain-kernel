"""Publish immutable judgments under current host authority with no overwrite."""

from __future__ import annotations

from dataclasses import dataclass, field
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from domain_kernel._evaluation.application.judging import Action, DecisionSet, authorize

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel._evaluation.application.judging import Authority
    from domain_kernel._evaluation.application.tasks import ScoringTask
    from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class Judgments:
    """A proposed decision set becomes usable only through a verified read or publication."""

    record: DecisionSet
    _approved: ContentHash | None = field(default=None, init=False, repr=False)

    def verified(self) -> DecisionSet:
        """Return a validated snapshot for pure grading without another host or file call."""
        if self._approved != self.record.digest:
            raise ValueError("Use verified judgments")
        return self.record

    def _validate(
        self, *, task: ScoringTask, expected_digest: ContentHash, parent: Judgments | None
    ) -> None:
        if self.record.seal != task.seal or self.record.digest != expected_digest:
            raise ValueError("Judgment digest or assignment mismatch")
        if self.record.parent_digest != (parent.verified().digest if parent else None) or (
            parent and parent.record.seal != task.seal
        ):
            raise ValueError("Incorrect judgment history")
        _ = self.record.findings()

    @classmethod
    def read(
        cls,
        *,
        path: Path,
        expected_digest: ContentHash,
        task: ScoringTask,
        authority: Authority,
        parent: Judgments | None = None,
    ) -> Judgments:
        """Verify canonical bytes, required coverage, assignment, history and live grant."""
        if path.is_symlink():
            raise ValueError("Expected an immutable judgment file")
        record = DecisionSet.deserialize(payload=path.read_bytes(), expected_hash=expected_digest)
        validated = cls(record=record)
        validated._validate(task=task, expected_digest=expected_digest, parent=parent)
        authorize(record=record, action=Action.READ, authority=authority)
        object.__setattr__(validated, "_approved", expected_digest)
        return validated

    def write(
        self,
        *,
        path: Path,
        expected_digest: ContentHash,
        task: ScoringTask,
        authority: Authority,
        parent: Judgments | None = None,
    ) -> Judgments:
        """Recheck the grant immediately before the exclusive link. Reconcile by read on error."""
        self._validate(task=task, expected_digest=expected_digest, parent=parent)
        record = DecisionSet.deserialize(
            payload=self.record.serialize(), expected_hash=expected_digest
        )
        authorize(record=record, action=Action.WRITE, authority=authority)
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as pending:
            _ = pending.write(record.serialize())
            pending.close()
            authorize(record=record, action=Action.WRITE, authority=authority)
            path.hardlink_to(pending.name)
        validated = Judgments(record=record)
        object.__setattr__(validated, "_approved", expected_digest)
        return validated
