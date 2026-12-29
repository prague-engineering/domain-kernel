"""Hold real SDK input fixed while varying only scripted responses."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from benchmarks.diagnostics.freight import DIRECT, DRAFT, ISSUED, PARSED, REVIEW, exercise
from benchmarks.diagnostics.parity import Material, Passage, Question, Role
from benchmarks.diagnostics.trace import Stage

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.diagnostics.freight import Mode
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
    (loss,) = result.trace.defects()
    assert loss.by == onset
    assert loss.exact
    rows = {row.stage: row for row in result.trace.rows}
    assert rows[Stage.RAW].outcome == ("changed" if mode in {"reversed", "conflated"} else "ok")
    assert rows[Stage.REOPENED].outcome == reopened
    assert (rows[Stage.AUTOMATED].state == "failed") == (mode in {"rejected", "bad-review"})
    assert (result.work.terminal == "incomplete") == (mode in {"rejected", "bad-review"})

    if mode == "targeted":
        assert [send.stage for send in result.work.attempts] == [
            "schema-compact-draft",
            "whole-graph",
            "targeted",
        ]
        assert rows[Stage.AUTOMATED].outcome == "ok"
        assert rows[Stage.REPAIR].outcome == "changed"
        assert result.trace.grounded_gap is True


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
    assert [a.sdk_attempt for a in result.work.attempts] == [1, 2, 1]
    stages = {row.stage: row for row in result.trace.rows}
    assert stages[Stage.RAW].state == "failed"
    assert stages[Stage.NORMALIZED].outcome == "ok"
    assert stages[Stage.AUTOMATED].outcome == "ok"
    assert stages[Stage.REOPENED].outcome == "ok"
    assert (workspace / "attempts.json").read_bytes() == result.work.model_dump_json().encode()
    assert result.terminal is not None
    assert (workspace / "terminal.json").read_bytes() == result.terminal.model_dump_json().encode()
