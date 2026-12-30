"""Synthetic preflight decisions with independent recorded chronology."""

import json

import pytest
from pydantic import ValidationError

from benchmarks.diagnostics.protocol import Fixture, Protocol, Register, check_lineage
from tests.support.diagnostic import authority, plan, register


def test_independent_slot_cannot_use_an_exposed_template() -> None:
    with pytest.raises(ValueError, match="lineage"):
        check_lineage(entries=(("mortgage", ("template",)), ("translated", ("TEMPLATE",))))
    with pytest.raises(ValueError, match="lineage"):
        check_lineage(entries=(("missing-review", ("doc",)), ("sibling", ("missing-review",))))


@pytest.mark.parametrize("split", ["regression", "validation", "protected"])
def test_split_change_cannot_grant_independence(split: str) -> None:
    item = register().entries[0]
    with pytest.raises(ValidationError):
        _ = Fixture.model_validate({**item.model_dump(), "split": split})


def test_recheck_exposure_and_redact_before_release() -> None:
    host = authority()
    snapshot = register()
    item = snapshot.entries[0]
    host.verify(at=4, plan=plan(), current=snapshot, approvals=host.released)
    sibling = item.model_copy(update={"variant": "translated"})
    changed = Register(revision="next", entries=(item, sibling))
    assert changed.redacted() == (("D001", "development"), ("D001", "development"))
    for current in (
        changed,
        *(
            Register(revision=snapshot.revision, entries=(item.model_copy(update=change),))
            for change in ({"rights": "revoked"}, {"ancestry": ("different",)}, {"access": ("A",)})
        ),
    ):
        with pytest.raises(PermissionError, match="Recheck"):
            host.verify(at=4, plan=plan(), current=current, approvals=host.released)


def test_late_missing_backdated_changed_or_wrong_scope() -> None:
    host = authority()
    study = plan()
    (first,) = host.released
    late = first.model_copy(update={"witnessed_at": host.assignment_time})
    backdated = first.model_copy(update={"signed_at": 1})
    for approvals in ((), (first, first), (backdated,)):
        with pytest.raises(PermissionError, match="approval"):
            host.verify(at=4, plan=study, current=register(), approvals=approvals)
    for wrong in (late, backdated, first.model_copy(update={"signer": "peer"})):
        received = host.model_copy(update={"released": (wrong,)})
        with pytest.raises(PermissionError, match="late"):
            received.verify(at=4, plan=study, current=register(), approvals=received.released)
    for altered in (
        study.model_copy(update={"mode": "live"}),
        study.model_copy(
            update={"rule": study.rule.model_copy(update={"critical_omissions": ("other",)})}
        ),
        study.model_copy(
            update={
                "profiles": (
                    study.profiles[0].model_copy(update={"cost_basis": "changed"}),
                    study.profiles[1],
                )
            }
        ),
    ):
        with pytest.raises(PermissionError):
            host.verify(at=4, plan=altered, current=register(), approvals=host.released)
    with pytest.raises(PermissionError, match="scope"):
        host.verify(at=4, plan=study, current=register(), approvals=host.released, reproducing=True)


@pytest.mark.parametrize(
    "omit",
    [
        "critical_errors",
        "critical_omissions",
        "checkpoint",
        "max_repairs",
        "uncertainty",
        "rationale",
        "stopping",
    ],
)
def test_incomplete_rule_has_no_defaults(omit: str) -> None:
    payload = plan().model_dump_json(exclude={"rule": {omit}})
    with pytest.raises(ValidationError):
        _ = Protocol.model_validate_json(payload)


def test_assignment_order_and_independent_allocation() -> None:
    host = authority()
    study = plan()
    _, *others = study.tasks
    with pytest.raises(PermissionError):
        host.verify(
            at=4,
            plan=study.model_copy(update={"tasks": tuple(reversed(study.tasks))}),
            current=register(),
            approvals=host.released,
        )
    for actor in ("judge1", "author", "verifier", " CREATOR "):
        with pytest.raises(ValueError, match="allocation"):
            study.model_copy(update={"executor": actor}).verify_tasks(register())
    with pytest.raises(ValueError, match="Unmatched"):
        study.model_copy(update={"tasks": tuple(others)}).verify_tasks(register())


def test_exposure_to_a_sibling_disqualifies_reviewer_across_family() -> None:
    study = plan()
    original = register().entries[0]
    sibling = original.model_copy(update={"variant": "related", "access": ("A",)})
    record = Register(revision="revision", entries=(original, sibling))
    expanded = study.model_copy(update={"executor": "A"})
    with pytest.raises(ValueError, match="allocation"):
        expanded.verify_tasks(record)


def test_arm_identity_must_not_appear_on_ballots() -> None:
    study = plan()
    first, *others = study.tasks
    with pytest.raises(ValidationError):
        _ = type(first).model_validate({**first.model_dump(), "blind_id": "open-mock-hosted"})
    with pytest.raises(ValueError, match="allocation"):
        study.model_copy(
            update={"tasks": (first.model_copy(update={"blind_id": others[0].blind_id}), *others)}
        ).verify_tasks(register())


@pytest.mark.parametrize("flag", ["rights_verified", "ancestry_verified", "exposed"])
def test_require_explicit_boolean_affirmations_in_register(flag: str) -> None:
    original = register().entries[0]
    assert Fixture.model_validate_json(original.model_dump_json()) == original
    with pytest.raises(ValidationError):
        _ = Fixture.model_validate_json(original.model_dump_json(exclude={flag}))
    for value in (1, 0, "true", None):
        payload = json.dumps({**original.model_dump(mode="json"), flag: value})
        with pytest.raises(ValidationError):
            _ = Fixture.model_validate_json(payload)
    pending = original.model_copy(update={flag: False})
    snapshot = register().model_copy(update={"entries": (pending,)})
    host = authority().model_copy(update={"m06_register": snapshot.digest()})
    with pytest.raises(PermissionError, match="rights"):
        host.verify(plan=plan(), current=snapshot, approvals=host.released, at=4)
