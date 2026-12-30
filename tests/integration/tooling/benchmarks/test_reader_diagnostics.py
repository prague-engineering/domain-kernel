"""Hold real SDK input fixed while varying only scripted responses."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from pydantic import JsonValue, TypeAdapter

from benchmarks.diagnostics.freight import DIRECT, DRAFT, ISSUED, PARSED, REVIEW, exercise, packet
from benchmarks.diagnostics.observations import EditMark, inspect_trace, receipts
from benchmarks.diagnostics.parity import Material, Passage, Question, Role
from benchmarks.diagnostics.reconstruction import reconstruct
from benchmarks.diagnostics.recording import Specification
from benchmarks.diagnostics.trace import Stage
from benchmarks.diagnostics.views import View
from benchmarks.procurement_run import DirectDraft
from domain_kernel import Client, ClientConfiguration

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.diagnostics.freight import Mode, Result
    from benchmarks.diagnostics.trace import Arm

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_two_installed_paths_and_reopened_result(tmp_path: Path) -> None:
    compact = await exercise(workspace=tmp_path / "compact", arm="open", mode="positive")
    direct = await exercise(workspace=tmp_path / "direct", arm="direct", mode="positive")
    assert tuple(row.spec for row in compact.work.attempts) == (DRAFT, REVIEW)
    assert tuple(row.spec for row in direct.work.attempts) == (DIRECT,)
    assert compact.work.conditions.model_copy(update={"order": 2}) == direct.work.conditions
    assert (
        compact.work.conditions.questions
        == "0baa374de23f8e990c273bfdd05cfe1bc460cc7def239626dd1fd14fba297de2"
    )
    material = Material(
        variant="positive",
        purpose="Track freight billing.",
        as_of="2026-01-01",
        questions=(Question(id="charges", text="Which freight amounts must remain distinct?"),),
        roles=(
            Role(
                role="observed_practice",
                publisher="warehouse",
                effective_from=None,
                effective_until=None,
                supersedes=None,
            ),
        ),
        passages=(
            Passage(
                parsed=PARSED,
                issued=ISSUED,
                citations="ded6702ff2e48ff7202d57003cd69547141c35daeee1ecb7a252aa6fd4cc4a98",
            ),
        ),
    )
    assert material.question_pin() == compact.work.conditions.questions
    for result in (compact, direct):
        work = result.work
        assert material.matches(work, extraction_only=True)
        folder = "direct" if work.arm == "direct" else "compact"
        rebuilt = await reconstruct(
            packet=packet(),
            root=tmp_path / folder / "inputs",
            workspace=tmp_path / (folder + "-replay"),
            work=work,
        )
        assert rebuilt.matches(work)
        assert rebuilt.complete
        assert {p.meaning for p in rebuilt.terminal.proposals} == {
            "Freight estimate USD 80",
            "Final freight charge USD 95",
        }
        assert work.finished_stages()
        assert work.terminal == "complete"
        assert work.total_tokens(output=False) == 0
        assert work.total_tokens(output=True) is None
        assert work.transport_identities == tuple(a.identity for a in work.attempts)
        assert not result.trace.defects()
        assert result.terminal is not None
        assert {(p.title, p.meaning) for p in result.terminal.proposals} == {
            ("Estimate", "Freight estimate USD 80"),
            ("Final", "Final freight charge USD 95"),
        }
        assert all(p.evidence for p in result.terminal.proposals)
        assert all("negative_probes" not in a.request_bytes for a in work.attempts)
    assert compact.terminal
    assert direct.terminal
    proposals = View.from_blind(compact.terminal)
    controls = View.from_blind(direct.terminal)
    # Give both arms identical qualifications to isolate the actual quote rendering cue.
    aligned = controls.model_copy(
        update={
            "proposals": tuple(
                p.model_copy(update={"conditions": q.conditions})
                for p, q in zip(controls.proposals, proposals.proposals, strict=True)
            )
        }
    )
    assert not aligned.same_model(proposals)
    assert aligned.for_grading().same_model(proposals.for_grading())
    phases = {row.stage: row for row in direct.trace.rows}
    assert phases[Stage.AUTOMATED].state == phases[Stage.REPAIR].state == "not applicable"
    assert phases[Stage.REVIEWED].state == "unobserved"
    stages = {row.stage: row for row in compact.trace.rows}
    assert stages[Stage.REOPENED].outcome == "ok"
    assert stages[Stage.ADMITTED].state == "unobserved"
    assert stages[Stage.REPAIR].state == "not applicable"


@pytest.mark.parametrize(
    ("mode", "onset", "reopened"),
    [
        ("reversed", "raw", "changed"),
        ("worsened", "automated", "changed"),
        ("rejected", "automated", "ok"),
        ("bad-review", "automated", "ok"),
        ("targeted", "repair", "changed"),
        ("dropped", "automated", "changed"),
        ("conflated", "raw", "changed"),
    ],
)
async def test_observe_first_and_terminal_independently(
    tmp_path: Path, mode: Mode, onset: str, reopened: str
) -> None:
    result = await exercise(workspace=tmp_path / mode, arm="open", mode=mode)
    if mode in {"rejected", "bad-review"}:
        assert not result.trace.defects()
        assert result.work.attempts[-1].stage == "whole-graph"
    else:
        (loss,) = result.trace.defects()
        assert loss.by == onset
        assert loss.exact
    rows = {row.stage: row for row in result.trace.rows}
    assert rows[Stage.RAW].outcome == ("changed" if mode in {"reversed", "conflated"} else "ok")
    assert rows[Stage.RAW].phase == rows[Stage.NORMALIZED].phase == "first"
    assert rows[Stage.ADMITTED].phase == rows[Stage.RECONCILED].phase == "terminal"
    assert rows[Stage.REOPENED].outcome == reopened
    assert (rows[Stage.AUTOMATED].state == "failed") == (mode in {"rejected", "bad-review"})
    assert (result.work.terminal == "incomplete") == (mode in {"rejected", "bad-review"})

    if mode in ("targeted", "worsened"):
        _check_edit_marks(result)

    if mode == "conflated":
        first, check = result.work.attempts
        assert check.raw is not None
        rejected = check.raw.replace('["E1.1", "E1.2"]', '["E1.99"]')
        assert rejected != check.raw
        altered = check.model_copy(update={"raw": rejected})
        assert altered.structured()
        incomplete = await reconstruct(
            packet=packet(),
            root=tmp_path / mode / "inputs",
            workspace=tmp_path / "replay-incomplete",
            work=result.work.model_copy(update={"attempts": (first, altered)}),
        )
        assert not incomplete.complete
        assert [p.meaning for p in incomplete.terminal.proposals] == ["Freight estimate USD 80"]

    if mode == "targeted":
        rebuilt = await reconstruct(
            packet=packet(),
            root=tmp_path / mode / "inputs",
            workspace=tmp_path / "replay-target",
            work=result.work,
        )
        assert rebuilt.matches(result.work)
        assert rebuilt.complete
        assert [send.stage for send in result.work.attempts] == [
            "schema-compact-draft",
            "whole-graph",
            "targeted",
        ]
        assert rows[Stage.AUTOMATED].outcome == "ok"
        assert rows[Stage.REPAIR].outcome == "changed"
        assert result.trace.grounded_gap is True
        first, whole, last = result.work.attempts
        assert whole.raw
        reply = TypeAdapter(dict[str, JsonValue]).validate_json(whole.raw)
        assert reply["checks"]
        reply["checks"] = []
        changed = whole.model_copy(update={"raw": json.dumps(reply)})
        no_trigger = result.work.model_copy(update={"attempts": (first, changed, last)})
        with pytest.raises(ValueError, match="attempts remain"):
            _ = await reconstruct(
                packet=packet(),
                root=tmp_path / mode / "inputs",
                workspace=tmp_path / "replay-no-gap",
                work=no_trigger,
            )


@pytest.mark.parametrize("arm", ["open", "direct"])
async def test_failed_first_answer_is_not_lost(tmp_path: Path, arm: Arm) -> None:
    result = await exercise(workspace=tmp_path / arm, arm=arm, mode="malformed")
    work = result.work
    assert work.terminal != "complete"
    assert not work.finished_stages()
    assert [a.sdk_attempt for a in work.attempts] == ([1, 2, 3, 4] if arm == "open" else [None])
    assert len({a.identity for a in work.attempts}) == len(work.attempts)
    assert work.attempts[0].raw == '{"concepts":'
    rows = {row.stage: row for row in result.trace.rows}
    assert rows[Stage.RAW].state == "failed"
    assert rows[Stage.NORMALIZED].state == "not reached"


async def test_partial_upsert_preserves_untouched_estimate(tmp_path: Path) -> None:
    result = await exercise(workspace=tmp_path / "partial", arm="open", mode="partial")
    assert result.work.terminal == "complete"
    assert result.trace.defects() == ()


async def test_recovered_draft_keeps_first_failure_and_later_review(tmp_path: Path) -> None:
    workspace = tmp_path / "recovered"
    result = await exercise(workspace=workspace, arm="open", mode="recovered")
    assert result.work.terminal == "complete"
    assert result.work.finished_stages()
    assert not result.work.attempts[0].structured()
    attempts = result.work.attempts
    client = Client(config=ClientConfiguration(base_dir=workspace / "sdk"))
    project = await client.get_project(name="discovery")
    model = await project.get_model(name="observed")
    (run,) = (await model.list_discovery_runs()).items
    history = await model.get_discovery_history(run_id=run.id)
    recorded = [
        (f"{run.id.value}/{request.id}", request.stage, attempt.ordinal)
        for invocation in history.invocations
        for request in invocation.requests
        for attempt in request.attempts
    ]
    assert [item[2] for item in recorded] == [1, 2, 1]
    assert [(a.request_id, a.spec.stage, a.sdk_attempt) for a in attempts] == recorded
    first, retry, review = attempts
    assert first.request_bytes == retry.request_bytes
    assert result.work.ordered((DRAFT, REVIEW))
    for change in ({"sdk_attempt": 1}, {"request_id": "unrelated"}):
        altered = (first, retry.model_copy(update=change), review)
        assert not result.work.model_copy(update={"attempts": altered}).ordered((DRAFT, REVIEW))
    stages = {row.stage: row for row in result.trace.rows}
    assert stages[Stage.RAW].state == "failed"
    assert stages[Stage.NORMALIZED].outcome == "ok"
    assert stages[Stage.AUTOMATED].outcome == "ok"
    assert stages[Stage.REOPENED].outcome == "ok"
    assert (workspace / "attempts.json").read_bytes() == result.work.model_dump_json().encode()
    assert result.terminal is not None
    assert (workspace / "terminal.json").read_bytes() == result.terminal.model_dump_json().encode()


async def test_rebuild_refuses_a_detached_draft_or_extra_review_attempt(tmp_path: Path) -> None:
    original = await exercise(workspace=tmp_path / "original", arm="open", mode="positive")
    first, review = original.work.attempts
    payload = TypeAdapter(dict[str, JsonValue]).validate_json(review.request_bytes)
    context = payload["context_json"]
    assert isinstance(context, str)
    frame = TypeAdapter(dict[str, JsonValue]).validate_json(context)
    frame["draft"] = {"concepts": [], "relationships": [], "questions": []}
    payload["context_json"] = json.dumps(frame)
    changed = review.model_copy(update={"request_bytes": json.dumps(payload)})
    assert Specification.from_payload(changed.request_bytes) == review.spec
    for name, calls in (("alternative", (first, changed)), ("extra", (first, review, review))):
        work = original.work.model_copy(update={"attempts": calls})
        with pytest.raises(ValueError, match=r"Different SDK request|attempts remain"):
            _ = await reconstruct(
                packet=packet(),
                root=tmp_path / "original" / "inputs",
                workspace=tmp_path / name,
                work=work,
            )


async def test_rebuild_applies_the_unchanged_direct_limits(tmp_path: Path) -> None:
    original = await exercise(workspace=tmp_path / "original", arm="direct", mode="positive")
    (answer,) = original.work.attempts
    assert answer.raw is not None
    draft = DirectDraft.model_validate_json(answer.raw)
    assert {p.id for p in draft.proposals} == {"estimate", "final"}
    for name, change in (
        ("at-limit", {"clarifications": ("unsure",) * 126}),
        ("over", {"clarifications": ("unsure",) * 127}),
        ("duplicate", {"proposals": (*draft.proposals, draft.proposals[0])}),
    ):
        modified = answer.model_copy(
            update={"raw": draft.model_copy(update=change).model_dump_json()}
        )
        work = original.work.model_copy(update={"attempts": (modified,)})
        if name == "at-limit":
            assert modified.structured()
            rebuilt = await reconstruct(
                packet=packet(),
                root=tmp_path / "original" / "inputs",
                workspace=tmp_path / name,
                work=work,
            )
            assert rebuilt.complete
        else:
            assert not modified.structured()
            with pytest.raises(ValueError, match="frozen schema"):
                _ = await reconstruct(
                    packet=packet(),
                    root=tmp_path / "original" / "inputs",
                    workspace=tmp_path / name,
                    work=work,
                )


@pytest.mark.parametrize("mode", ["unissued", "off-topic"])
async def test_filtering_before_review_never_counts_as_an_edit(tmp_path: Path, mode: Mode) -> None:
    result = await exercise(workspace=tmp_path / mode, arm="open", mode=mode)
    first, review = result.work.attempts
    assert first.raw is not None
    assert ("E1.99" if mode == "unissued" else "other") in first.raw
    assert review.stage == "whole-graph"
    assert review.raw
    edits = TypeAdapter(dict[str, JsonValue]).validate_json(review.raw)
    assert edits["drop"] == []
    assert edits["upsert"] == {"concepts": [], "relationships": [], "questions": []}
    phases = {row.stage: row for row in result.trace.rows}
    assert phases[Stage.RAW].outcome == "ok"
    assert phases[Stage.BINDING].state == "unobserved"
    for stage in (Stage.NORMALIZED, Stage.AUTOMATED, Stage.RECONCILED, Stage.REOPENED):
        reading = phases[stage].reading
        assert reading
        assert reading.value == ("final=Final freight charge USD 95",)
    defects = result.trace.defects()
    assert len(defects) == 1
    loss = defects[0]
    if mode == "unissued":
        assert (loss.after, loss.by, loss.exact) == ("raw", "cited", True)
    else:
        assert (loss.after, loss.by, loss.exact) == ("cited", "normalized", False)


async def test_real_direct_rebuild_exposes_extra_charges_unanchored_claims_and_questions(
    tmp_path: Path,
) -> None:
    result = await exercise(workspace=tmp_path / "original", arm="direct", mode="positive")
    assert result.terminal
    original = View.from_blind(result.terminal)
    assert original.grounded()
    (answer,) = result.work.attempts
    assert answer.raw
    draft = DirectDraft.model_validate_json(answer.raw)
    first, last = draft.proposals
    levy = first.model_copy(
        update={"id": "levy", "meaning": "Charge USD 600 per shipment", "evidence": ()}
    )
    digests = {original.digest()}
    alterations = (
        ("levy", DirectDraft(proposals=(first, last, levy), clarifications=())),
        (
            "stripped",
            DirectDraft(
                proposals=tuple(p.model_copy(update={"evidence": ()}) for p in draft.proposals),
                clarifications=(),
            ),
        ),
        ("questions", DirectDraft(proposals=(), clarifications=(first.meaning, last.meaning))),
    )
    for name, changed in alterations:
        modified = answer.model_copy(update={"raw": changed.model_dump_json()})
        work = result.work.model_copy(update={"attempts": (modified,)})
        rebuilt = await reconstruct(
            packet=packet(),
            root=tmp_path / "original" / "inputs",
            workspace=tmp_path / name,
            work=work,
        )
        assert rebuilt.complete
        neutral = View.from_blind(rebuilt.terminal)
        digests.add(neutral.digest())
        if name == "questions":
            assert not neutral.proposals
            assert neutral.clarifications == (first.meaning, last.meaning)
            assert not original.targets().keys() & neutral.targets().keys()
        else:
            assert not neutral.grounded()
    assert len(digests) == len(alterations) + 1


def _check_edit_marks(result: Result) -> None:
    (loss,) = result.trace.defects()
    before = ("estimate=Freight estimate USD 80", "final=Final freight charge USD 95")
    swapped = ("estimate=Final freight charge USD 95", "final=Freight estimate USD 80")
    sends = receipts(result.work)
    marks = tuple(
        EditMark(
            question="charges",
            observable="charge roles",
            stage=stage,
            exchange=sends[stage].exchange(),
            before=before,
            proposed=swapped if stage.value == loss.by else before,
        )
        for stage in (Stage.AUTOMATED, Stage.REPAIR)
        if stage in sends
    )
    verified = inspect_trace(
        result.trace, sends=sends, edits=marks, duration_ns=result.work.elapsed_ns
    )
    assert verified.losses == (loss,)
    assert not verified.confirmed  # An edit witness alone cannot settle semantic harm.
    for altered in (
        marks[:-1],
        (*marks[:-1], marks[-1].model_copy(update={"proposed": before})),
    ):
        disputed = inspect_trace(
            result.trace, sends=sends, edits=altered, duration_ns=result.work.elapsed_ns
        )
        assert not disputed.confirmed
        assert marks[-1].stage in disputed.gaps
        (bounded,) = disputed.losses
        assert not bounded.exact
        assert bounded.by == "reconciled"
        assert bounded.after == ("automated" if loss.by == "repair" else "normalized")
