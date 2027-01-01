import json

import pytest

from development.factory_parent import evaluate

BASE, A, B, C = (letter * 40 for letter in "0123")
type Record = dict[str, object]


def child(name: str, **changes: object) -> Record:
    return {
        "id": name,
        "parent": "P",
        "related": True,
        "ready": True,
        "authorized": True,
        "contract": name + "-v1",
        "frozen": True,
        "external_clear": True,
        "blocked": False,
        "requires": [] if name == "a" else ["a"],
        "owner": name,
        **changes,
    }


def integrated(name: str, base: str, head: str, **changes: object) -> Record:
    return child(
        name,
        delivery={
            "base": base,
            "commit": head,
            "focused": head,
            "review": head,
            "acceptance": head,
            "rounds": 1,
            "reviewer": "r",
            "acceptor": "v",
            **changes,
        },
    )


def checkpoint(head: str, **changes: object) -> Record:
    return {
        "head": head,
        "tested": head,
        "status": "passed",
        "equivalent": True,
        "jobs": "run-1",
        "full": True,
        **changes,
    }


def snapshot(**changes: object) -> Record:
    return {
        "resume": True,
        "active": None,
        "action": "start",
        "base": BASE,
        "parent": "P",
        "limits_clear": True,
        "children": [child("a"), child("b")],
        "elapsed": 12,
        "work": [[1, 6], [4, 8]],
        "waiting": [[3, 7], [5, 10]],
        **changes,
    }


def final(**changes: object) -> Record:
    return snapshot(
        **{
            "action": "complete",
            "children": [integrated("a", BASE, A), integrated("b", A, B)],
            "ci": checkpoint(B),
            "draft": True,
            "authorized_pr": True,
            "precommit": B,
            "combined_review": B,
            "combined_reviewer": "rr",
            "parent_acceptor": "vv",
            "parent_acceptance": B,
            "criteria": {"a": B, "b": B},
            "explainer": B,
            "merge_clear": B,
            "combined_rounds": 1,
            **changes,
        }
    )


def decide(state: Record) -> object:
    return evaluate(json.dumps(state))["decision"]


def test_default_hold_and_interval_union() -> None:
    state = snapshot()
    assert evaluate(json.dumps(state)) == {
        "decision": "start",
        "child": "a",
        "elapsed": 12,
        "idle": 5,
        "overlap": 5,
    }
    del state["action"]
    assert decide(state) == "hold"
    for raw in ("{", "{}", '{"action":"start","action":"start"}'):
        assert evaluate(raw)["decision"] == "hold"


@pytest.mark.parametrize(
    "change",
    [
        {"ready": False},
        {"authorized": False},
        {"parent": "Q"},
        {"related": False},
        {"blocked": True},
        {"external_clear": False},
        {"frozen": False},
        {"contract": " "},
        {"requires": ["b"]},
        {"requires": ["external"]},
        {"ready": 1},
        {"id": "a"},
    ],
)
def test_unsafe_admission(change: Record) -> None:
    assert decide(snapshot(children=[child("a"), child("b", **change)])) == "hold"


def test_one_ahead_only_during_active_review_or_ci() -> None:
    first = integrated("a", BASE, A, review="running", acceptance="pending")
    children = [first, child("b"), child("c")]
    state = snapshot(children=children, draft=True, authorized_pr=True, ci=checkpoint(A))
    assert decide(state) == "start"
    children[1] = integrated("b", A, B)
    assert decide(state) == "hold"
    children[0] = integrated("a", BASE, A)
    assert (
        decide(
            snapshot(
                children=children,
                ci=checkpoint(A, status="running"),
                draft=True,
                authorized_pr=True,
            )
        )
        == "hold"
    )
    children[1] = child("b")
    assert (
        decide(
            snapshot(
                children=children,
                ci=checkpoint(A, status="running"),
                draft=True,
                authorized_pr=True,
            )
        )
        == "start"
    )


@pytest.mark.parametrize("failure", ["failed", "cancelled", "skipped", "pending", C])
def test_pause_on_missing_or_bad_evidence(failure: str) -> None:
    for key in ("focused", "review", "acceptance"):
        assert (
            decide(
                snapshot(
                    draft=True,
                    authorized_pr=True,
                    ci=checkpoint(A),
                    children=[integrated("a", BASE, A, **{key: failure}), child("b")],
                )
            )
            == "hold"
        )
    assert decide(final(ci=checkpoint(B, status=failure))) == "hold"


def test_checkpoint_coalescing_and_authorization() -> None:
    state = snapshot(
        action="checkpoint",
        children=[integrated("a", BASE, A), child("b")],
        precommit=A,
        explainer=A,
    )
    assert decide(state) == "hold"
    state["authorized_pr"] = True
    assert decide(state) == "checkpoint"
    state["draft"] = True
    assert decide(state) == "hold"
    state["ci"] = checkpoint(A)
    assert decide(state) == "hold"
    assert decide(final(action="checkpoint", ci=checkpoint(A, status="running"))) == "hold"
    assert decide(final(action="checkpoint", ci=checkpoint(A))) == "checkpoint"


@pytest.mark.parametrize(
    "change",
    [
        {"combined_review": A},
        {"combined_reviewer": "a"},
        {"parent_acceptor": "b"},
        {"ci": checkpoint(B, tested=C), "local_sdk": B},
        {"children": [integrated("a", BASE, A, reviewer="a"), integrated("b", A, B)]},
        {"parent_acceptance": None},
        {"criteria": {"a": A, "b": B}},
        {"criteria": {"a": B}},
        {"ci": checkpoint(A)},
        {"ci": checkpoint(B, full=False)},
        {"ci": checkpoint(B, tested=C)},
        {"ci": checkpoint(B, equivalent=False)},
        {"draft": False},
        {"merge_clear": A},
        {"precommit": A},
        {"explainer": A},
        {"combined_rounds": 3},
        {"limits_clear": False},
        {"work": [[1, 13]]},
        {"children": [integrated("a", BASE, C), integrated("b", A, B)]},
        {"children": [integrated("a", BASE, A), integrated("b", A, A)]},
    ],
)
def test_final_requires_fresh_complete_evidence(change: Record) -> None:
    assert decide(final(**change)) == "hold"


def test_exact_sdk_reuse_and_local_gap() -> None:
    assert evaluate(json.dumps(final()))["sdk"] == "reuse"
    assert decide(final()) == "complete"
    assert decide(final(ci=checkpoint(B, tested=C, merge=C), local_sdk=B)) == "complete"
    assert decide(final(ci=checkpoint(B, equivalent=False), local_sdk=B)) == "complete"
    assert decide(final(ci=checkpoint(B, status="failed"), local_sdk=B)) == "hold"


@pytest.mark.parametrize("field", ["focused", "review", "acceptance"])
@pytest.mark.parametrize("result", ["failed", "cancelled", BASE])
@pytest.mark.parametrize("transitive", [False, True])
def test_fix_checks_untargeted_prerequisites(field: str, result: str, *, transitive: bool) -> None:
    root = integrated("a", BASE, A, **{field: result})
    middle = [integrated("middle", A, B)] if transitive else []
    target = (
        {**integrated("b", B, C, review="failed"), "requires": ["middle"]}
        if transitive
        else integrated("b", A, B, review="failed")
    )
    state = snapshot(
        action="fix",
        draft=True,
        authorized_pr=True,
        ci=checkpoint(A),
        fixes=[{"child": "b", "workspace": "one", "paths": ["b.py"]}],
        children=[root, *middle, target],
    )
    assert decide(state) == "hold"
    state["children"] = [root, *middle, {**target, "requires": []}]
    assert decide(state) == "fix"
    state["children"] = [integrated("a", BASE, A), *middle, target]
    assert decide(state) == "fix"


def test_fix_preserves_one_child_ahead_during_review() -> None:
    state = snapshot(
        action="fix",
        draft=True,
        authorized_pr=True,
        ci=checkpoint(A),
        fixes=[{"child": "b", "workspace": "one", "paths": ["b.py"]}],
        children=[
            integrated("a", BASE, A, review="running", acceptance="pending"),
            integrated("b", A, B, review="failed"),
        ],
    )
    assert decide(state) == "fix"


def test_parallel_fix_requires_isolation_and_disjoint_ownership() -> None:
    fixes = [
        {"child": "a", "workspace": "one", "paths": ["a.py"]},
        {"child": "b", "workspace": "two", "paths": ["b.py"]},
    ]
    state = final(
        action="fix",
        fixes=fixes,
        combined_review=None,
        combined_rounds=0,
        children=[
            integrated("a", BASE, A, review="failed"),
            integrated("b", A, B, review="failed"),
        ],
    )
    assert decide(state) == "hold"
    state["children"] = [
        integrated("a", BASE, A, review="failed"),
        child(
            "b",
            requires=[],
            delivery={
                "base": A,
                "commit": B,
                "review": "failed",
                "focused": B,
                "acceptance": "pending",
                "rounds": 1,
                "reviewer": "r",
                "acceptor": "v",
            },
        ),
    ]
    assert decide(state) == "fix"
    for key in ("paths", "workspace", "child"):
        assert decide({**state, "fixes": [fixes[0], {**fixes[1], key: fixes[0][key]}]}) == "hold"


def test_explicit_resume_single_writer_and_recovery() -> None:
    for key in ("resume", "active"):
        state = snapshot()
        del state[key]
        assert decide(state) == "hold"
    assert decide(snapshot(resume=False)) == "hold"
    assert decide(snapshot(active="a")) == "hold"
    for status in ("failed", "cancelled"):
        ci = checkpoint(A, status=status)
        assert (
            decide(
                snapshot(
                    ci=ci,
                    draft=True,
                    authorized_pr=True,
                    children=[integrated("a", BASE, A), child("b")],
                )
            )
            == "hold"
        )
        assert decide(final(action="checkpoint", ci=ci)) == "hold"
        expected = "checkpoint" if status == "failed" else "hold"
        assert decide(final(action="checkpoint", ci=ci, recovery=B)) == expected


def test_missing_ci_and_unverified_ownership_hold() -> None:
    assert decide(snapshot(draft=True, authorized_pr=True)) == "hold"
    assert decide(snapshot(children=[child("a"), child("b", contract="a-v1")])) == "hold"
    assert decide(snapshot(children=[integrated("a", BASE, A, acceptor="a"), child("b")])) == "hold"


def test_rebuilt_chain_recovery_does_not_reuse_superseded_ci() -> None:
    ci = checkpoint(C, status="failed")
    assert decide(final(action="checkpoint", ci=ci, recovery=B)) == "hold"
    assert decide(final(action="checkpoint", ci=ci, recovery=B, superseded=C)) == "checkpoint"
    assert decide(final(ci=checkpoint(C), superseded=C, recovery=B)) == "hold"
    assert (
        decide(final(action="checkpoint", ci=checkpoint(B, status="failed"), recovery=B)) == "hold"
    )
    assert (
        decide(final(action="checkpoint", ci=checkpoint(B, status="cancelled"), recovery=B))
        == "checkpoint"
    )


def test_elapsed_limits_and_review_reservation() -> None:
    assert decide(snapshot(elapsed=3600)) == "hold"
    assert decide(final(elapsed=14400)) == "hold"
    assert decide(final(combined_rounds=2)) == "complete"
    assert decide(final(action="checkpoint", ci=checkpoint(A), combined_rounds=3)) == "hold"


def test_parent_cannot_deliver_its_own_requirement() -> None:
    children = [
        {**item, "parent": "a"} for item in [integrated("a", BASE, A), integrated("b", A, B)]
    ]
    assert decide(final(parent="a", children=children)) == "hold"


@pytest.mark.parametrize("role", ["reviewer", "acceptor"])
def test_group_owners_cannot_validate_siblings(role: str) -> None:
    children = [integrated("a", BASE, A, **{role: "b"}), integrated("b", A, B, **{role: "a"})]
    assert decide(final(children=children)) == "hold"


@pytest.mark.parametrize("acceptance", ["pending", "running", A])
def test_first_focused_handoff_precedes_further_dispatch(acceptance: str) -> None:
    state = snapshot(
        action="checkpoint",
        authorized_pr=True,
        precommit=A,
        explainer=A,
        children=[
            integrated("a", BASE, A, review="pending", acceptance=acceptance, rounds=0),
            child("b"),
        ],
    )
    assert decide(state) == "checkpoint"
    for result in ("failed", "cancelled", B):
        state["children"] = [
            integrated("a", BASE, A, review=result, acceptance=acceptance),
            child("b"),
        ]
        assert decide(state) == "hold"
        state["children"] = [
            integrated("a", BASE, A, review="pending", acceptance=result, rounds=0),
            child("b"),
        ]
        assert decide(state) == "hold"


@pytest.mark.parametrize("count", [1, 2, 3])
def test_no_dispatch_or_late_initial_draft(count: int) -> None:
    children = [integrated("a", BASE, A), integrated("b", A, B), integrated("c", B, C)][:count]
    state = snapshot(children=[*children, child("d")], authorized_pr=True)
    assert decide(state) == "hold"
    head = (A, B, C)[count - 1]
    assert decide({**state, "action": "checkpoint", "precommit": head, "explainer": head}) == (
        "checkpoint" if count == 1 else "hold"
    )


def test_diagnosed_cancellation_after_last_successful_round() -> None:
    state = final(
        action="checkpoint",
        recovery=B,
        ci=checkpoint(B, status="cancelled"),
        children=[integrated("a", BASE, A, rounds=2), integrated("b", A, B)],
    )
    assert decide(state) == "checkpoint"
    for change in (
        {"combined_review": None},
        {"combined_review": A},
        {"combined_rounds": 2},
        {"recovery": A},
        {"combined_reviewer": None},
        {"ci": checkpoint(A, status="cancelled")},
    ):
        assert decide({**state, **change}) == "hold"


def test_ci_blockers_require_failed_run_and_explicit_attribution() -> None:
    state = final(action="fix", fixes=[{"child": "b", "workspace": "one", "paths": ["b.py"]}])
    assert decide({**state, "ci": checkpoint(B, status="failed", blockers=["b"])}) == "fix"
    for ci in (
        checkpoint(B, status="failed"),
        checkpoint(B, status="failed", blockers=["a"]),
        checkpoint(B, status="failed", blockers=["a", "b"]),
        checkpoint(B, status="failed", blockers=["b", "unknown"]),
        checkpoint(A, status="failed", blockers=["b"]),
        checkpoint(B, status="cancelled", blockers=["b"]),
        checkpoint(B, blockers=["b"]),
    ):
        assert decide({**state, "ci": ci}) == "hold"


def test_combined_failure_is_bound_to_current_head_and_round() -> None:
    failure = {"head": B, "round": 1, "blockers": ["b"]}
    state = final(
        action="fix",
        combined_review=None,
        combined_failure=failure,
        fixes=[{"child": "b", "workspace": "one", "paths": ["b.py"]}],
    )
    assert decide(state) == "fix"
    for change in (
        {"head": A},
        {"round": 0},
        {"round": 2},
        {"blockers": ["a"]},
        {"blockers": ["a", "b"]},
        {"blockers": ["b", "unknown"]},
    ):
        assert decide({**state, "combined_failure": {**failure, **change}}) == "hold"
    for change in (
        {"combined_review": B},
        {"combined_rounds": 0},
        {"combined_reviewer": None},
        {"combined_rounds": 2, "combined_failure": {**failure, "round": 2}},
        {"action": "complete", "fixes": list[Record](), "combined_review": B},
    ):
        assert decide({**state, **change}) == "hold"


def test_stale_recovery_cannot_authorize_an_otherwise_valid_step() -> None:
    assert decide(final(recovery=A)) == "hold"
    assert decide(final(action="checkpoint", ci=checkpoint(A), recovery=A)) == "hold"
    assert (
        decide(final(children=[integrated("a", BASE, A, rounds=0), integrated("b", A, B)]))
        == "hold"
    )


def test_first_checkpoint_can_precede_acceptance() -> None:
    state = snapshot(
        action="checkpoint",
        authorized_pr=True,
        precommit=A,
        explainer=A,
        children=[integrated("a", BASE, A, acceptance="pending"), child("b")],
    )
    assert decide(state) == "checkpoint"


@pytest.mark.parametrize("status", ["cancelled", "failed"])
def test_unresolved_ci_pauses_dependent_fixes(status: str) -> None:
    first = integrated("a", BASE, A)
    state = snapshot(
        draft=True,
        authorized_pr=True,
        ci=checkpoint(A, status="running"),
        children=[first, child("b")],
    )
    assert decide(state) == "start"
    second = integrated("b", A, B, review="failed")
    state.update(
        action="fix",
        ci=checkpoint(A, status=status),
        children=[first, second],
        fixes=[{"child": "b", "workspace": "one", "paths": ["b.py"]}],
    )
    assert decide(state) == "hold"
    assert decide({**state, "ci": checkpoint(A)}) == "fix"
    assert decide({**state, "children": [first, {**second, "requires": []}]}) == "fix"


@pytest.mark.parametrize("field", ["review", "acceptance", "focused"])
def test_cancelled_checkpoint_reruns_only_its_original_revision(field: str) -> None:
    state = snapshot(
        action="checkpoint",
        draft=True,
        authorized_pr=True,
        ci=checkpoint(A, status="cancelled"),
        recovery=A,
        precommit=A,
        explainer=A,
        children=[integrated("a", BASE, A), integrated("b", A, B, **{field: "failed"})],
    )
    assert decide(state) == "checkpoint"
    for key in ("recovery", "precommit", "explainer"):
        assert decide({**state, key: B}) == "hold"
    state["children"] = [integrated("a", BASE, A), integrated("b", A, B)]
    assert decide(state) == "checkpoint"
    assert decide({**state, "recovery": B, "precommit": B, "explainer": B}) == "hold"
    state["children"] = [integrated("a", BASE, A, **{field: "failed"}), integrated("b", A, B)]
    assert decide(state) == "hold"


def test_cancellation_rerun_retains_blockers_in_the_checkpoint() -> None:
    state = final(
        action="checkpoint",
        ci=checkpoint(A, status="cancelled"),
        recovery=A,
        precommit=A,
        explainer=A,
        combined_review=None,
    )
    failure = {"head": B, "round": 1, "blockers": ["b"]}
    assert decide({**state, "combined_failure": failure}) == "checkpoint"
    failure["blockers"] = ["a"]
    assert decide({**state, "combined_failure": failure}) == "hold"
    assert (
        decide(
            final(
                action="checkpoint", ci=checkpoint(C, status="cancelled"), superseded=C, recovery=B
            )
        )
        == "hold"
    )
