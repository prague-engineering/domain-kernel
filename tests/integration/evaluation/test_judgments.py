"""Exercise both authority boundaries using synthetic, blind record assignments."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.evaluation import digest
from tests.support.scoring import revised

if TYPE_CHECKING:
    from collections.abc import Sequence

pytestmark = pytest.mark.integration


class Host:
    """Independent synthetic grant log."""

    def __init__(self, *, deny: int | None = None, alias: bool = False) -> None:
        """Allow one checkpoint to be revoked or two aliases to share a person."""
        self.deny: int | None = deny
        self.alias: bool = alias
        self.calls: list[bool] = []

    def authorize(self, *, record: ev.DecisionSet, action: ev.Action) -> Sequence[ev.Grant]:
        """Log each authorization and return canonical principals."""
        assert action in (ev.Action.READ, ev.Action.WRITE)
        self.calls.append(len(self.calls) + 1 != self.deny)
        if not self.calls[-1]:
            return ()
        return tuple(
            ev.Grant(
                vote=v.digest,
                principal="one" if self.alias else v.reviewer,
                role=v.role,
                blinded=True,
                independent=True,
                qualified=True,
            )
            for v in record.votes
        )


def sample(*, protected: bool = False) -> tuple[ev.ScoringTask, ev.Observation, ev.DecisionSet]:
    task, out = orders.example(events=False)
    if protected:
        task = revised(
            task, case=replace(task.case, case=replace(task.case.case, split=ev.Split.PROTECTED))
        )
    assert task.seal
    target = ev.Review(
        id="date",
        observable=ev.ObservableId("receipt"),
        group=ev.WitnessGroupId("support-receipt"),
        source=out.citations[1].location,
        purpose=ev.Purpose.THRESHOLD,
    )
    seal = replace(task.seal, reviews=(target,))
    task = replace(task, seal=seal)
    first, second = (
        ev.Vote(
            assignment=seal.digest,
            target="date",
            reviewer=who,
            role=ev.ReviewerRole.GRADER,
            verdict=v,
            rationale="Checked the receipt.",
        )
        for who, v in (("x", ev.Finding.ACCEPT), ("y", ev.Finding.REJECT))
    )
    third = replace(
        first,
        reviewer="z",
        role=ev.ReviewerRole.ADJUDICATOR,
        disputes=(first.digest, second.digest),
    )
    return task, out, ev.DecisionSet(seal=seal, votes=(first, second, third))


def test_judgments_disagreement_history_and_withdrawal(tmp_path: Path) -> None:
    assert hasattr(ev, "Judgments")
    task, out, original = sample(protected=True)
    path = tmp_path / "original"
    change = tmp_path / "corrected"
    parent = None
    for target in (path, change):
        record = (
            original
            if parent is None
            else replace(
                original,
                parent_digest=original.digest,
                votes=tuple(
                    replace(
                        v, verdict=ev.Finding.REJECT, rationale="Rechecked conflicting evidence"
                    )
                    if v.role == ev.ReviewerRole.ADJUDICATOR
                    else v
                    for v in original.votes
                ),
            )
        )
        expected = digest(record.serialize())
        proposed = ev.Judgments(record=record)
        host = Host(deny=2)
        with pytest.raises(PermissionError):
            _ = proposed.write(
                path=target, expected_digest=expected, task=task, authority=host, parent=parent
            )
        assert host.calls == [True, False]
        assert not target.exists()
        with pytest.raises(FileNotFoundError):
            _ = ev.Judgments.read(
                path=target, expected_digest=expected, task=task, authority=Host(), parent=parent
            )
        host = Host()
        written = proposed.write(
            path=target, expected_digest=expected, task=task, authority=host, parent=parent
        )
        assert host.calls == [True, True]
        verified = ev.Judgments.read(
            path=target, expected_digest=expected, task=task, authority=Host(), parent=parent
        )
        assert written == verified
        assert path.read_bytes() == original.serialize()
        with pytest.raises(FileExistsError):
            _ = proposed.write(
                path=target, expected_digest=expected, task=task, authority=Host(), parent=parent
            )
        if parent is None:
            parent = verified
    first = ev.Judgments.read(
        path=path, expected_digest=original.digest, task=task, authority=Host()
    )
    second = ev.Judgments.read(
        path=change,
        expected_digest=digest(change.read_bytes()),
        task=task,
        authority=Host(),
        parent=first,
    )
    before = ev.score(task=task, observation=out, judgments=first)
    after = ev.score(task=task, observation=out, judgments=second, previous=before)
    assert (before.recall.numerator, after.recall.numerator) == (3, 2)
    assert after.previous == before.digest
    assert ev.score(task=task, observation=out, judgments=first).serialize() == before.serialize()
    assert (
        ev.score(task=task, observation=out, judgments=second, previous=before).serialize()
        == after.serialize()
    )
    assert b"receipt" not in task.case.input.serialize()
    assert path.read_bytes() == original.serialize()


def test_judgments_reject_untrusted_or_stale_sets_at_each_boundary(tmp_path: Path) -> None:
    task, out, record = sample()
    path = tmp_path / "saved"
    dest = tmp_path / "new"
    with pytest.raises(ValueError, match="verified"):
        _ = ev.score(task=task, observation=out, judgments=ev.Judgments(record=record))
    first, second, third = record.votes
    seal = record.seal
    other = digest(b"other")
    variants = [
        replace(record, votes=v)
        for v in (
            (first, first, third),
            (first,),
            (first, second),
            (first, second, replace(third, reviewer=first.reviewer)),
            (first, second, replace(third, disputes=(first.digest, other))),
            (replace(first, assignment=other), second, third),
            (replace(first, target="wrong"), second, third),
        )
    ]
    variants.extend(
        replace(record, seal=s)
        for s in (
            replace(seal, blind_id="guess"),
            replace(seal, stage=ev.Stage.PENDING),
            replace(seal, alternative=ev.AlternativeId("events")),
            replace(seal, output_digest=other),
            replace(seal, scope=replace(seal.scope, profile="x")),
            replace(seal, guide_digest=other),
            replace(seal, manifest=replace(seal.manifest, input_digest=other)),
            replace(seal, manifest=replace(seal.manifest, rubric_digest=other)),
            replace(seal, manifest=replace(seal.manifest, case_revision=other)),
            replace(seal, manifest=replace(seal.manifest, expectation_digest=other)),
        )
    )
    for row in variants:
        _ = path.write_bytes(row.serialize())
        with pytest.raises(ValueError, match=r"judgment|decision|assignment|adjudication"):
            _ = ev.Judgments.read(
                path=path, expected_digest=row.digest, task=task, authority=Host()
            )
        with pytest.raises(ValueError, match=r"judgment|decision|assignment|adjudication"):
            _ = ev.Judgments(record=row).write(
                path=dest, expected_digest=row.digest, task=task, authority=Host()
            )
        assert not dest.exists()
    _ = path.write_bytes(record.serialize())
    for host in (Host(deny=1), Host(alias=True)):
        with pytest.raises(PermissionError):
            _ = ev.Judgments.read(
                path=path, expected_digest=record.digest, task=task, authority=host
            )
        with pytest.raises(PermissionError):
            _ = ev.Judgments(record=record).write(
                path=dest,
                expected_digest=record.digest,
                task=task,
                authority=Host(deny=1) if not host.alias else host,
            )
    with pytest.raises(ValueError, match="expected bytes"):
        _ = ev.Judgments.read(path=path, expected_digest=other, task=task, authority=Host())
    with pytest.raises(ValueError, match="digest"):
        _ = ev.Judgments(record=record).write(
            path=dest, expected_digest=other, task=task, authority=Host()
        )
    payload = record.serialize().replace(b"{", b'{"unexpected":1,', 1)
    _ = path.write_bytes(payload)
    with pytest.raises(ValueError, match=r"Invalid|invalid"):
        _ = ev.Judgments.read(
            path=path, expected_digest=digest(payload), task=task, authority=Host()
        )
    assert not dest.exists()


def test_judgments_atomic_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task, _, record = sample()
    path = tmp_path / "winner"

    def publish(target: Path) -> bool:
        try:
            _ = ev.Judgments(record=record).write(
                path=target, expected_digest=record.digest, task=task, authority=Host()
            )
        except FileExistsError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(publish, [path, path])) == 1
    assert path.read_bytes() == record.serialize()
    link = Path.hardlink_to

    def interrupt(self: Path, target: str) -> None:
        if self.name == "after":
            link(self, target)
        raise InterruptedError

    monkeypatch.setattr(Path, "hardlink_to", interrupt)
    for name in ("before", "after"):
        with pytest.raises(InterruptedError):
            _ = publish(tmp_path / name)
    assert not (tmp_path / "before").exists()
    assert (
        ev.Judgments.read(
            path=tmp_path / "after", expected_digest=record.digest, task=task, authority=Host()
        ).record
        == record
    )


def test_judgments_require_blind_mapping_and_complete_cohort(tmp_path: Path) -> None:
    assert hasattr(ev, "rescore")
    task, attrs = orders.example(events=False)
    event_task, events = orders.example(events=True)
    assert task.seal
    observed = replace(attrs, emissions=(replace(attrs.emissions[0], name="compact"),))
    old = orders.reseal(
        task=replace(task, seal=replace(task.seal, alternative=None)), observed=observed
    )
    previous = (
        ev.score(task=old, observation=observed),
        ev.score(task=event_task, observation=events),
    )
    assert previous[0].supported is None
    saved = tuple(p.serialize() for p in previous)
    key = task.key.expectations
    base = key.alternatives[0]
    slot = ev.SlotId("compact")
    compact = ev.Alternative(
        id=ev.AlternativeId("new"),
        slots=(replace(base.slots[0], id=slot),),
        assignments=tuple(replace(a, slot=slot) for a in base.assignments),
    )
    changed = replace(
        key,
        alternatives=(*key.alternatives, compact),
        rubric=replace(key.rubric, id=ev.RubricId("v2"), selection=ev.Selection.BLIND_ADJUDICATION),
    )
    unauthorized = revised(old, key=replace(changed, rubric=key.rubric), alternative="new")
    with pytest.raises(ValueError, match="cohort"):
        _ = ev.score(task=unauthorized, observation=observed, previous=previous[0])
    revisions: list[ev.Revision] = []
    for current, alternative in ((old, "new"), (event_task, "events")):
        new = revised(current, key=changed, alternative=alternative)
        assert new.seal
        label = ev.Review(
            id="form",
            observable=None,
            group=None,
            source=attrs.citations[0].location,
            purpose=ev.Purpose.MAPPING,
        )
        seal = replace(new.seal, reviews=(label,))
        new = replace(new, seal=seal)
        left, right = (
            ev.Vote(
                assignment=seal.digest,
                target="form",
                reviewer=who,
                role=ev.ReviewerRole.GRADER,
                verdict=ev.Finding.ACCEPT,
                rationale="Same facts under both encodings",
            )
            for who in ("x", "y")
        )
        third = replace(
            left,
            role=ev.ReviewerRole.ADJUDICATOR,
            reviewer="z",
            disputes=(left.digest, right.digest),
        )
        record = ev.DecisionSet(seal=seal, votes=(left, right, third))
        approved = ev.Judgments(record=record).write(
            path=tmp_path / seal.blind_id, expected_digest=record.digest, task=new, authority=Host()
        )
        revisions.append(ev.Revision(task=new, judgments=approved))
    with pytest.raises(ValueError, match="cohort"):
        _ = ev.rescore(previous=previous, revisions=revisions[:1])
    updated = ev.rescore(previous=previous, revisions=revisions)
    assert [r.recall.numerator for r in updated] == [3, 3]
    assert [r.previous for r in updated] == [p.digest for p in previous]
    assert tuple(p.serialize() for p in previous) == saved
    assert (
        ev.compare_reports(before=updated[0], after=updated[1]).agreement.numerator
        == updated[0].recall.denominator
    )


def test_judgments_do_not_bypass_the_observation_seal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task, out, record = sample()
    assert task.seal
    policy = ev.Policy(
        version="sealed", thresholds=(ev.Threshold(measure=ev.Measure.RECALL, minimum_bps=10000),)
    )
    seal = replace(task.seal, policy_digest=policy.digest)
    task = replace(task, seal=seal)
    first, second, third = (replace(v, assignment=seal.digest) for v in record.votes)
    record = ev.DecisionSet(
        seal=seal, votes=(first, second, replace(third, disputes=(first.digest, second.digest)))
    )
    path = tmp_path / "approved"
    host = Host()
    approved = ev.Judgments(record=record).write(
        path=path, expected_digest=record.digest, task=task, authority=host
    )
    saved = (out.serialize(), task.key.serialize(), path.read_bytes(), path.stat().st_mtime_ns)

    def denied(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Scoring attempted egress or reader invocation")

    monkeypatch.setattr("socket.socket.connect", denied)
    monkeypatch.setattr(ev.EvaluationCase, "prepare", denied)
    result = ev.score(task=task, observation=out, judgments=approved, policy=policy)
    with pytest.raises(ValueError, match="seal"):
        _ = ev.score(
            task=replace(task, seal=None), observation=out, judgments=approved, policy=policy
        )
    with pytest.raises(ValueError, match="seal"):
        _ = ev.score(
            task=task, observation=replace(out, emissions=()), judgments=approved, policy=policy
        )
    assert result.verdict == ev.Verdict.PASS
    assert (
        ev.score(task=task, observation=out, judgments=approved, policy=policy).serialize()
        == result.serialize()
    )
    assert saved == (
        out.serialize(),
        task.key.serialize(),
        path.read_bytes(),
        path.stat().st_mtime_ns,
    )
    assert host.calls == [True, True]
