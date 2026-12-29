"""An explicitly synthetic permutation of controls, with no independent family credit."""

from dataclasses import replace

import pytest

from benchmarks.diagnostics.protocol import Register, Task
from benchmarks.diagnostics.study import Ledger, Methods, Study, Submission, Witness
from benchmarks.diagnostics.trace import fingerprint
from tests.support.diagnostic_records import (
    MATERIAL,
    observed_witness,
    simulated_study,
    simulated_submission,
)

CATEGORIES = ("roles", "exception", "negative", "ambiguity", "long-table", "instructions")
ASSIGNMENTS = 72
REPRODUCTIONS = 8


def _tasks(*, repeat: bool) -> tuple[Task, ...]:
    result: list[Task] = []
    for number, trial in enumerate((2,) if repeat else (1, 2, 3)):
        for i, name in enumerate(CATEGORIES[:2] if repeat else CATEGORIES):
            for j, profile in enumerate(("mock-hosted", "mock-local")):
                direct = (number + i + j) % 2
                for arm in ("direct", "open") if direct else ("open", "direct"):
                    result.append(
                        Task(
                            variant=name,
                            trial=trial,
                            profile=profile,
                            arm=arm,
                            blind_id=fingerprint(f"private/{repeat}/{len(result)}".encode())[:24],
                        )
                    )
    return tuple(result)


def _matrix(*, repeat: bool = False) -> Study:
    base = simulated_study()
    materials = tuple(MATERIAL.model_copy(update={"variant": name}) for name in CATEGORIES)
    methods = Methods(
        materials=materials,
        items=tuple(
            method.model_copy(update={"variant": name})
            for name in CATEGORIES
            for method in base.methods.items
        ),
    )
    register = Register(
        revision="probes",
        entries=tuple(
            base.register.entries[0].model_copy(
                update={
                    "variant": name,
                    "family": name,
                    "source": fingerprint(name.encode()),
                    "categories": (name,),
                    "ancestry": (f"made-up/{name}",),
                    "inputs": material.digest(),
                }
            )
            for name, material in zip(CATEGORIES, materials, strict=True)
        ),
    )
    plan = base.plan.model_copy(
        update={
            "methods": methods.digest(),
            "register_digest": register.plan_digest(),
            "tasks": _tasks(repeat=False),
            "reproduction": _tasks(repeat=True),
        }
    )
    approval = base.approvals[0].model_copy(update={"plan": plan.digest()})
    host = base.authority.model_copy(
        update={
            "m06_register": register.digest(),
            "m11_protocol": plan.digest(),
            "released": (approval,),
            "expires_at": 1000,
            "reproduction": repeat,
            "operator": plan.verifier if repeat else plan.executor,
            "m11_receipt": "repeat-grant" if repeat else "primary-grant",
            "prior_attempts": ("primary-send",) if repeat else (),
        }
    )
    return Study(
        plan=plan, authority=host, approvals=(approval,), register=register, methods=methods
    )


def test_matrix_requires_all_cells_balanced_with_distinct_cold_ids() -> None:
    study = _matrix()
    plan = study.plan
    study.preflight(at=4)
    assert len(plan.tasks) == ASSIGNMENTS
    assert len(plan.reproduction) == REPRODUCTIONS
    first, *other = plan.tasks
    for changes in (
        {"tasks": tuple(other)},
        {"tasks": (*other, other[0])},
        {"tasks": (first.model_copy(update={"trial": 3}), *other)},
        {"tasks": tuple(sorted(plan.tasks, key=lambda t: t.arm))},
        {"reproduction": plan.reproduction[1:]},
        {"reproduction": ()},
        {"reproduction": (first, *plan.reproduction[1:])},
    ):
        with pytest.raises(ValueError, match=r"allocation|Unmatched|Unbalanced|subset"):
            plan.model_copy(update=changes).verify_tasks(study.register)
    profiles = study.reconcile(())
    assert sum(len(p.findings) for p in profiles) == ASSIGNMENTS
    assert all(len(s.missing) == s.assigned for p in profiles for s in (p.direct, p.compact))
    with pytest.raises(PermissionError):
        _ = study.reconcile((), reproducing=True)


def test_independent_repeat_cannot_relabel_a_primary_result() -> None:
    study = _matrix(repeat=True)
    with pytest.raises(PermissionError):
        _ = study.reconcile(())
    reports = study.reconcile((), reproducing=True)
    assert sum(len(p.findings) for p in reports) == REPRODUCTIONS
    with pytest.raises(ValueError, match="Unexpected"):
        _ = study.reconcile((simulated_submission(study.plan.tasks[0], 1),), reproducing=True)
    base = simulated_study()
    row = simulated_submission(base.plan.tasks[1], 2)
    witness = observed_witness(base, row).model_copy(
        update={"blind_id": study.plan.reproduction[0].blind_id, "attempt_ids": ("primary-send",)}
    )
    with pytest.raises(ValueError, match="replay"):
        _ = study.reconcile((), witnesses=(witness,), reproducing=True)


def test_regardless_of_identical_answers_repeated_attempts_are_invalid() -> None:
    study = simulated_study()
    first, second = (simulated_submission(t, i) for i, t in enumerate(study.plan.tasks[:2], 1))
    a, b = observed_witness(study, first), observed_witness(study, second)
    duplicate = b.model_copy(update={"attempt_ids": a.attempt_ids[:1]})
    with pytest.raises(ValueError, match="replay"):
        _ = study.reconcile((first, second), witnesses=(a, duplicate))


def test_reproduction_grant_requires_its_own_host_and_role() -> None:
    study = _matrix(repeat=True)
    for change in ({"prior_attempts": ()}, {"operator": study.plan.executor}, {"m11_receipt": ""}):
        with pytest.raises(PermissionError):
            replace(study, authority=study.authority.model_copy(update=change)).preflight(
                at=4, reproducing=True
            )


def _result(study: Study, task: Task, index: int) -> tuple[Submission, Witness]:
    item = next(e for e in study.register.entries if e.variant == task.variant)
    row = simulated_submission(task, index)
    conditions = row.work.conditions.model_copy(update={"evidence": item.source})
    traces = tuple(
        t.model_copy(
            update={
                "key": t.key.model_copy(
                    update={"family": item.family, "variant": item.variant, "source": item.source}
                )
            }
        )
        for t in row.traces
    )
    work = row.work.model_copy(update={"conditions": conditions, "cost_micro_usd": index})
    row = row.model_copy(update={"work": work, "traces": traces})
    if index in (1, 2):
        end = "timeout" if index == 1 else "ineligible"
        work = row.work.model_copy(
            update={
                "terminal": "failed" if index == 1 else end,
                "context_tokens": 42 if index == 1 else 32769,
                "reason": end,
            }
        )
        assert row.clock is not None
        row = row.model_copy(
            update={"work": work, "clock": row.clock.model_copy(update={"end": end})}
        )
    votes = tuple(
        v.model_copy(update={"output_digest": row.evidence_digest(), "sealed_at": 410})
        for v in row.initial
    )
    row = row.model_copy(update={"initial": votes})
    observed = observed_witness(study, row).model_copy(
        update={"inputs": item.inputs, "screened_at": 400}
    )
    return row, observed


@pytest.mark.parametrize("repeat", [False, True])
def test_sealed_replay_keeps_full_denominators_and_separates_profiles(*, repeat: bool) -> None:
    study = _matrix(repeat=repeat)
    tasks = study.plan.reproduction if repeat else study.plan.tasks
    results = [_result(study, t, i) for i, t in enumerate(tasks, 1)]
    ledger = Ledger(
        plan=study.plan.digest(),
        grant=study.authority.m11_receipt,
        reproduction=repeat,
        submissions=tuple(r for r, _ in results),
        witnesses=tuple(w for _, w in results),
    )
    payload = ledger.model_dump_json().encode()
    hosted, local = study.replay(payload=payload, expected_digest=ledger.digest())
    size = len(tasks) // 4
    assert hosted.direct.assigned == hosted.compact.assigned == size
    assert len(hosted.compact.failures) == len(hosted.direct.failures) == 1
    assert all(r.successful for r in local.findings), local.findings[0].limitations
    assert sum(r.completed for r in hosted.findings) == len(hosted.findings) - 2
    assert sum(r.delivery.cost_micro_usd or 0 for p in (hosted, local) for r in p.findings) == sum(
        range(1, len(tasks) + 1)
    )
    assert hosted.pairs()[0].difference["cost_micro_usd"] is None
    assert len(local.pairs()) == size
    assert {p.difference["cost_micro_usd"] for p in local.pairs()} == {-1, 1}
    span = hosted.series()[0].metrics["cost_micro_usd"]
    assert span.low == 1
    assert span.high == (1 if repeat else 49)
    with pytest.raises(ValueError, match="ledger"):
        _ = study.replay(payload=payload + b" ", expected_digest=ledger.digest())
    other = ledger.model_copy(update={"grant": "another"})
    with pytest.raises(ValueError, match="ledger"):
        _ = study.replay(payload=other.model_dump_json().encode(), expected_digest=other.digest())
