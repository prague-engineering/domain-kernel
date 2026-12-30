"""Capture synthetic arms once or inspect sealed rows without calling a gateway."""

import asyncio
import sys
from hashlib import sha256
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

import domain_kernel
from benchmarks import evaluation
from benchmarks.diagnostics.archive import Scorecard
from benchmarks.diagnostics.controls import SUBJECT, controls
from benchmarks.diagnostics.freight import (
    DIRECT,
    DRAFT,
    EXPECTED,
    PAGE,
    PARSED,
    PARSER,
    PROFILE,
    QUESTION,
    REVIEW,
    SOURCE,
    TARGETED,
    Mode,
    Result,
    exercise,
)
from benchmarks.diagnostics.metrics import Reference, Rubric, checkpoint
from benchmarks.diagnostics.trace import (
    INVENTORY,
    Arm,
    Artifact,
    Bundle,
    Digest,
    Stage,
    fingerprint,
)
from benchmarks.diagnostics.views import Link, View
from benchmarks.procurement_data import EvidenceKey, Target
from domain_kernel import evaluation as ev
from domain_kernel.discovery.infrastructure.checkpoints import Checkpoints

ASSIGNED: tuple[tuple[Arm, Mode], ...] = (
    ("open", "positive"),
    ("direct", "positive"),
    ("open", "reversed"),
    ("open", "worsened"),
    ("open", "rejected"),
    ("open", "targeted"),
    ("open", "bad-review"),
    ("open", "dropped"),
    ("open", "partial"),
    ("open", "conflated"),
    ("open", "unissued"),
    ("open", "off-topic"),
    ("open", "recovered"),
    ("open", "malformed"),
    ("direct", "malformed"),
)


def _subject() -> str:
    root = Path(domain_kernel.__file__).parent
    checksum = sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            checksum.update(
                path.relative_to(root).as_posix().encode()
                + b"\0"
                + sha256(path.read_bytes()).digest()
            )
    return checksum.hexdigest()


class Freeze(Artifact):
    """This manifest contains synthetic assignments only and grants no live authority."""

    version: Literal["synthetic.freight.v4"] = "synthetic.freight.v4"
    subject: Digest
    source: Digest
    parser: Digest
    capture: Digest
    profile: Digest
    questions: Digest
    stages: tuple[Digest, ...]
    inventory: Digest
    expected: tuple[str, ...]
    assignments: tuple[tuple[Arm, Mode], ...]
    stipulated: Digest


class Capture(Artifact):
    """Private packet including every raw response, failure and receipt."""

    manifest: Freeze
    results: tuple[Result, ...]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Reject missing assignments, contract drift and silent transport changes."""
        if (
            tuple((r.work.arm, r.trace.key.variant) for r in self.results)
            != self.manifest.assignments
        ):
            raise ValueError("Missing or reordered synthetic results")
        for order, result in enumerate(self.results, 1):
            work = result.work
            expected = (DRAFT, REVIEW, TARGETED) if work.arm == "open" else (DIRECT,)
            if (
                work.transport_identities != tuple(a.identity for a in work.attempts)
                or work.transport_endpoints != (fingerprint(b"in-process"),) * len(work.attempts)
                or any(send.endpoint_digest != fingerprint(b"in-process") for send in work.attempts)
                or work.conditions.profile.digest() != self.manifest.profile
                or work.conditions.evidence != self.manifest.source
                or (work.attempts and work.conditions.questions != self.manifest.questions)
                or result.trace.key.parser != self.manifest.parser
                or result.trace.key.capture != self.manifest.capture
                or result.trace.key.origin != "synthetic"
                or result.trace.key.arm != work.arm
                or result.trace.inventory != self.manifest.inventory
                or result.trace.expected != self.manifest.expected
                or result.contract != expected
                or work.conditions.order != order
                or not work.ordered(expected)
                or any(
                    not a.consistent(position=i, expected_model=PROFILE.model)
                    for i, a in enumerate(work.attempts, 1)
                )
            ):
                raise ValueError("Unreconciled scripted transport or effective request")
        return self

    def bundle(self) -> Bundle:
        """Detach stage observations from transport and model metadata."""
        return Bundle(
            subject=self.manifest.subject,
            protocol=self.manifest.digest(),
            traces=tuple(result.trace for result in self.results),
        )


def capture(directory: Path) -> str:
    """Preallocate a private run, then seal the complete synthetic series."""
    subject = _subject()
    parser = Path(domain_kernel.__file__).parent / "sources/infrastructure/docling_tables.py"
    if fingerprint(parser.read_bytes()) != PARSER or subject != SUBJECT:
        raise ValueError("Requalify changed installed reader")
    directory.mkdir(mode=0o700)
    fixed = controls()
    manifest = Freeze(
        subject=subject,
        source=fingerprint(PAGE),
        parser=PARSER,
        capture=PARSED,
        profile=PROFILE.digest(),
        questions=fingerprint(QUESTION.model_dump_json().encode()),
        stages=tuple(spec.digest() for spec in (DRAFT, REVIEW, TARGETED, DIRECT)),
        inventory=INVENTORY.digest(),
        expected=EXPECTED,
        assignments=ASSIGNED,
        stipulated=fixed.digest(),
    )
    Checkpoints.write_private(
        path=directory / "frozen.json", payload=manifest.model_dump_json().encode()
    )
    Checkpoints.write_private(
        path=directory / "stipulated.json", payload=fixed.model_dump_json().encode()
    )
    results: list[Result] = []
    for order, (arm, mode) in enumerate(ASSIGNED, 1):
        workspace = directory / f"{arm}-{mode}"
        result = asyncio.run(exercise(workspace=workspace, arm=arm, mode=mode, order=order))
        Checkpoints.write_private(
            path=workspace / "record.json", payload=result.model_dump_json().encode()
        )
        results.append(result)
    if _subject() != subject:
        raise ValueError("Reader changed during the controls")
    series = Capture(manifest=manifest, results=tuple(results))
    Checkpoints.write_private(
        path=directory / "series.json", payload=series.model_dump_json().encode()
    )
    rows = series.bundle()
    Checkpoints.write_private(path=directory / "rows.json", payload=rows.model_dump_json().encode())
    return series.digest()


def _freight_evidence(saved: Capture) -> str:
    """Evaluate the two independently stipulated amount roles on the sealed terminal views."""
    reference = Reference(
        targets=tuple(
            Target(
                id=role,
                question=QUESTION.id,
                kind="concept",
                meaning=meaning,
                disposition="required",
                evidence=(
                    EvidenceKey(
                        source="page",
                        locator='{"cells": "A2:B2", "kind": "cells", "sheet": "csv"}',
                        quote=meaning,
                    ),
                ),
            )
            for role, meaning in (value.split("=", 1) for value in EXPECTED)
        ),
        answers=EXPECTED,
    )
    rubric = Rubric.bind(reference, source=SOURCE)
    roster = {
        fingerprint(f"{saved.manifest.digest()}/{i}".encode())[:24]: saved.results[i]
        for i in range(len(saved.manifest.assignments))
    }

    def inspect_saved(identity: str) -> evaluation.Evidence:
        result = roster[identity]
        values: dict[str, float | None] = {"calls": len(result.work.attempts)}
        if result.terminal is None:
            values["assigned.recall"] = rubric.missing(identity)
        else:
            view = View.from_blind(result.terminal)
            stage = Stage.NORMALIZED if result.work.arm == "direct" else Stage.RECONCILED
            marks = tuple(
                Link(
                    question=QUESTION.id,
                    observable=p.title.lower(),
                    kind=p.kind,
                    position=i,
                    stage=stage,
                    value=p.meaning,
                    quote=p.meaning,
                )
                for i, p in enumerate(view.proposals, 1)
            )
            snap = checkpoint(
                view, rubric=rubric, links=marks, identity=identity, stage=ev.Stage.PENDING
            )
            if snap.unresolved:
                raise ValueError("Unmapped freight control")
            values.update(
                {
                    "assigned.recall": snap.recall.rate(),
                    "handoff.precision": snap.precision.rate(),
                    "handoff.evidence": snap.evidence.rate(),
                }
            )
        return evaluation.Evidence(
            identity=identity,
            delivery=result.work.terminal,
            assessed=result.terminal is not None,
            measures=tuple((k, v) for k, v in values.items() if v is not None),
        )

    report = evaluation.evaluate(assigned=tuple(roster), read=inspect_saved)
    return report.analyses[0].model_dump_json()


def replay(directory: Path, pin: str) -> None:
    """Reread sealed bytes. Never open an SDK workspace or dispatch work."""
    data = (directory / "series.json").read_bytes()
    if fingerprint(data) != pin:
        raise ValueError("Changed synthetic series")
    saved = Capture.model_validate_json(data)
    if (
        saved.digest() != pin
        or (directory / "frozen.json").read_bytes() != saved.manifest.model_dump_json().encode()
    ):
        raise ValueError("Changed assignment manifest")
    if (
        saved.manifest.assignments != ASSIGNED
        or saved.manifest.expected != EXPECTED
        or saved.manifest.source != SOURCE
    ):
        raise ValueError("Changed synthetic roster or expectations")
    for name, digest in (
        ("rows", saved.bundle().digest()),
        ("stipulated", saved.manifest.stipulated),
    ):
        rows = Bundle.replay(
            payload=(directory / f"{name}.json").read_bytes(), expected_digest=digest
        )
        _ = sys.stdout.write(f"replayed synthetic {name} {digest} observables {len(rows.traces)}\n")
    _ = sys.stdout.write(_freight_evidence(saved) + "\n")


def main() -> None:
    """Only explicit synthetic capture, fixed reread and public scorecard reconciliation."""
    match sys.argv[1:]:
        case ["capture", directory]:
            pin = capture(Path(directory))
            _ = sys.stdout.write(f"synthetic series SHA-256 {pin}\n")
        case ["replay", directory, pin]:
            replay(Path(directory), pin)
        case ["scorecard"]:
            scorecard = Scorecard.read(Path("docs/evidence/discovery-v23-scorecard.json"))
            for name, run in scorecard.runs.items():
                _ = sys.stdout.write(
                    f"historical {name} {run.model_dump_json(exclude={'cases'})}\n"
                )
            _ = sys.stdout.write(
                "Private unavailable. Historical 139 hashes, 5 replies, 65 cases/173 pages.\n"
            )
        case _:
            raise SystemExit("Use capture DIR, replay DIR SHA256 or scorecard.")


if __name__ == "__main__":
    main()
