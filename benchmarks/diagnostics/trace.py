"""Trace one predeclared observable at a time, keeping unsupported intervals open."""

from __future__ import annotations

import json
from collections import Counter
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, ClassVar, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from benchmarks.procurement_data import Record

type Text = Annotated[str, Field(min_length=1, pattern=r"\S")]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type BlindId = Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
type Phase = Literal["source", "first", "review", "repair", "terminal", "human", "reopen"]
type Arm = Literal["open", "direct"]
type Origin = Literal["synthetic", "live", "historical", "replayed", "recovered"]


def fingerprint(data: bytes, /) -> str:
    """Identify exact bytes, without newline conversion or normalization."""
    return sha256(data).hexdigest()


class Artifact(Record):
    """Freeze typed benchmark records. A digest identifies bytes, never authority."""

    model_config: ClassVar[ConfigDict] = ConfigDict(
        strict=True, allow_inf_nan=False, validate_default=True
    )

    def digest(self) -> str:
        """Hash this version's ordered fields."""
        return fingerprint(self.model_dump_json().encode())


class Stage(StrEnum):
    """Logical checkpoints for one pass, independent of provider call count."""

    ORIGINAL = "original"
    PARSED = "parsed"
    SELECTED = "selected"
    ISSUED = "issued"
    RAW = "raw"
    CITED = "cited"
    BINDING = "binding"
    NORMALIZED = "normalized"
    AUTOMATED = "automated"
    REPAIR = "repair"
    ADMITTED = "admitted"
    RECONCILED = "reconciled"
    REVIEWED = "reviewed"
    REOPENED = "reopened"


class Key(Artifact):
    """Shared dimensions of all rows in a trace."""

    family: Text
    variant: Text
    source: Digest
    parser: Digest
    capture: Digest
    question: Text
    arm: Arm
    profile: Text
    run: Text
    observable: Text
    origin: Origin


class Reading(Artifact):
    """An independently interpretable value. Empty means witnessed omission."""

    value: tuple[Text, ...]
    evidence: Text
    elapsed_ns: Annotated[int, Field(ge=0)] | None
    receipt: Text | None = None
    failure: Text | None = None


class Row(Artifact):
    """One stage under the shared key. Unavailable measurements stay null."""

    stage: Stage
    phase: Phase
    state: Literal["observed", "failed", "unobserved", "not reached", "not applicable"]
    reason: Text
    reading: Reading | None
    outcome: Literal["ok", "changed", "omitted", "failed"] | None


class Inventory(Artifact):
    """Version the stage contract before collecting any readings."""

    version: Literal["diagnostic.inventory.v3"] = "diagnostic.inventory.v3"
    required: tuple[Stage, ...] = tuple(Stage)
    direct_absent: tuple[Stage, ...] = (
        Stage.BINDING,
        Stage.ADMITTED,
        Stage.RECONCILED,
        Stage.AUTOMATED,
        Stage.REPAIR,
    )
    repair_if: Literal["grounded gap"] = "grounded gap"

    def absence(self, *, arm: Arm, stage: Stage, gap: bool | None) -> str | None:
        """Only known branch decisions can remove applicable work."""
        if arm == "direct" and stage in self.direct_absent:
            return (
                "Direct proposal only, no span binding, SDK admission, mapping or automatic edits"
            )
        if stage == Stage.REPAIR and gap is False:
            return "No grounded gap in observed automated review"
        return None


INVENTORY = Inventory()


def _phase(stage: Stage) -> Phase:
    if stage in (Stage.ORIGINAL, Stage.PARSED):
        return "source"
    phases: dict[Stage, Phase] = {
        Stage.AUTOMATED: "review",
        Stage.REPAIR: "repair",
        Stage.ADMITTED: "terminal",
        Stage.RECONCILED: "terminal",
        Stage.REVIEWED: "human",
        Stage.REOPENED: "reopen",
    }
    return phases.get(stage, "first")


class Trace(Artifact):
    """A complete inventory even when no response arrived."""

    version: Literal["diagnostic.rows.v3"] = "diagnostic.rows.v3"
    key: Key
    expected: tuple[Text, ...]
    inventory: Digest
    grounded_gap: bool | None
    stopped: Stage | None
    rows: tuple[Row, ...]

    @classmethod
    def collect(
        cls,
        *,
        key: Key,
        expected: tuple[str, ...],
        readings: dict[Stage, Reading],
        grounded_gap: bool | None = None,
        stopped: Stage | None = None,
    ) -> Self:
        """Materialize missing rows from the frozen contract, never from a caller's status."""
        rows = _rows(
            arm=key.arm, expected=expected, readings=readings, gap=grounded_gap, stopped=stopped
        )
        return cls(
            key=key,
            expected=expected,
            inventory=INVENTORY.digest(),
            grounded_gap=grounded_gap,
            stopped=stopped,
            rows=rows,
        )

    @model_validator(mode="after")
    def check(self) -> Self:
        """Reject omitted, relabelled, reordered or invented stage records on reread."""
        readings = {row.stage: row.reading for row in self.rows if row.reading is not None}
        if self.inventory != INVENTORY.digest() or self.rows != _rows(
            arm=self.key.arm,
            expected=self.expected,
            readings=readings,
            gap=self.grounded_gap,
            stopped=self.stopped,
        ):
            raise ValueError("Inconsistent diagnostic inventory")
        return self

    def expected_digest(self) -> str:
        """Bind the exact ordered independent answers without revealing them to a reader."""
        return fingerprint(
            json.dumps(self.expected, ensure_ascii=False, separators=(",", ":")).encode()
        )

    def defects(self, *, unverified: tuple[Stage, ...] | None = None) -> tuple[Defect, ...]:
        """Report changed values once, even when they persist into later stages."""
        if unverified is None:
            # A bare row cannot witness the dispatch of a failed SDK edit.
            unverified = tuple(
                row.stage
                for row in self.rows
                if row.stage in (Stage.REPAIR, Stage.AUTOMATED) and row.state == "failed"
            )
        active = tuple(row for row in self.rows if row.state != "not applicable")
        values = tuple(
            (row.stage.value, None if row.stage in unverified else _damage(row, self.expected))
            for row in active
        )
        positions = {row.stage.value: i for i, row in enumerate(active)}
        events = list(losses(stages=values))
        for index, row in enumerate(active):
            if row.state == "failed" and row.stage not in unverified:
                # A failed check is a witnessed failure but never a new semantic baseline.
                prior = next(
                    (
                        r.stage.value
                        for r in reversed(active[:index])
                        if r.reading is not None and r.stage not in unverified
                    ),
                    None,
                )
                events.append((prior, row.stage.value))
        return tuple(
            Defect(
                after=left,
                by=right,
                exact=left is not None and positions[right] == positions[left] + 1,
            )
            for left, right in sorted(events, key=lambda event: positions[event[1]])
        )


class Defect(Artifact):
    """A witnessed change after the last known value, at or before the next."""

    after: Text | None
    by: Text
    exact: bool


def _inversions(expected: tuple[str, ...], observed: tuple[str, ...]) -> tuple[str, ...]:
    """Track only reversed pairs that cannot be explained by omissions or extras."""
    if observed == expected:
        return ()
    slots: dict[str, list[int]] = {}
    for i, word in enumerate(expected):
        slots.setdefault(word, []).append(i)
    counts = Counter(observed)
    seen: Counter[str] = Counter()
    before: list[int] = []
    inversions: list[str] = []
    for word in observed:
        if word not in slots:
            continue
        positions = slots[word]
        # With duplicates, use the latest possible match here and the
        # earliest guaranteed match in the prefix. Never guess which copy fell out.
        delta = counts[word] - len(positions)
        latest = seen[word] + max(-delta, 0)
        if latest < len(positions):
            end = positions[latest]
            inversions.extend(f"reversed {start} {end}" for start in before if start > end)
        earliest = seen[word] - max(delta, 0)
        if earliest >= 0:
            before.append(positions[earliest])
        seen[word] += 1
    return tuple(inversions)


def _damage(row: Row, expected: tuple[str, ...]) -> tuple[str, ...] | None:
    """Track individual missing and added facts, even during partial recovery."""
    if row.reading is None or row.reading.failure:
        return None
    wanted = Counter(expected)
    actual = Counter(row.reading.value)
    lost = tuple("missing " + item for item in (wanted - actual).elements())
    extra = tuple("unexpected " + item for item in (actual - wanted).elements())
    return lost + extra + _inversions(expected, row.reading.value)


def losses(
    *, stages: tuple[tuple[str, tuple[str, ...] | str | None], ...]
) -> tuple[tuple[str | None, str], ...]:
    """Report only new damage relative to the last witnessed checkpoint."""
    prior = None
    previous: Counter[str] = Counter()
    changes: list[tuple[str | None, str]] = []
    for name, value in stages:
        if value is None:
            continue
        damage = (() if value == "ok" else (value,)) if isinstance(value, str) else value
        current = Counter(damage)
        if current - previous:
            changes.append((prior, name))
        prior, previous = name, current
    return tuple(changes)


def _rows(
    *,
    arm: Arm,
    expected: tuple[str, ...],
    readings: dict[Stage, Reading],
    gap: bool | None,
    stopped: Stage | None,
) -> tuple[Row, ...]:
    if gap is not None and (
        arm == "direct" or Stage.AUTOMATED not in readings or readings[Stage.AUTOMATED].failure
    ):
        raise ValueError("Require observed automatic review for the branch decision")
    if Stage.REPAIR in readings and gap is not True:
        raise ValueError("Require observed grounded gap before targeted repair")
    rows: list[Row] = []
    halted = False
    for stage in INVENTORY.required:
        observation = readings.get(stage)
        reason = INVENTORY.absence(arm=arm, stage=stage, gap=gap)
        if reason or halted:
            if observation or stopped == stage:
                raise ValueError("Unexpected work outside the stage inventory")
            row = Row(
                stage=stage,
                phase=_phase(stage),
                state="not applicable" if reason else "not reached",
                reason=reason or f"Stopped at {stopped}",
                reading=None,
                outcome=None,
            )
        elif observation is None:
            row = Row(
                stage=stage,
                phase=_phase(stage),
                state="unobserved",
                reason="No independent reading of applicable work",
                reading=None,
                outcome=None,
            )
        else:
            row = Row(
                stage=stage,
                phase=_phase(stage),
                state="failed" if observation.failure else "observed",
                reason=observation.failure or "Checked against pinned observable",
                reading=observation,
                outcome=_outcome(expected, observation),
            )
        rows.append(row)
        halted = halted or stopped == stage
    return tuple(rows)


def _outcome(
    expected: tuple[str, ...], reading: Reading
) -> Literal["ok", "changed", "omitted", "failed"]:
    if reading.failure:
        return "failed"
    if reading.value == expected:
        return "ok"
    return "changed" if reading.value else "omitted"


def rank(witnessed: set[tuple[str, str]]) -> tuple[tuple[str, int], ...]:
    """Count each affected family once per confirmed stage."""
    counts = Counter(stage for _, stage in witnessed)
    return tuple(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


class Bundle(Artifact):
    """Sealed handoff for #90, #105 and #106. Rereading has no transport."""

    version: Literal["diagnostic.bundle.v3"] = "diagnostic.bundle.v3"
    subject: Digest
    protocol: Digest
    traces: Annotated[tuple[Trace, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Keep identities unique and original provenance separate."""
        if (
            len({item.key.digest() for item in self.traces}) != len(self.traces)
            or len({item.key.origin for item in self.traces}) != 1
        ):
            raise ValueError("Duplicate observation key or mixed provenance")
        return self

    def ranking(self) -> tuple[tuple[str, int], ...]:
        """Triage by distinct affected families, then stage name. Exclude uncertain causes."""
        if any(t.key.origin != "synthetic" for t in self.traces):
            raise ValueError("Use the reconciled study for confirmed rankings")
        witnessed = {
            (trace.key.family, loss.by)
            for trace in self.traces
            for loss in trace.defects()
            if loss.exact
        }
        return rank(witnessed)

    @classmethod
    def replay(cls, *, payload: bytes, expected_digest: str) -> Self:
        """Verify the original bytes before deriving losses without re-running discovery."""
        if fingerprint(payload) != expected_digest:
            raise ValueError("Changed diagnostic bundle")
        result = cls.model_validate_json(payload)
        if result.digest() != expected_digest:
            raise ValueError("Noncanonical diagnostic bundle")
        return result
