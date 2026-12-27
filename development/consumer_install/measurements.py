"""Independently specify the ordered, observable outcomes required by AC-06 through AC-08."""

from __future__ import annotations

import json
import re
from typing import Final

from pydantic import TypeAdapter

type Measurement = tuple[str, dict[str, object]]

_NO_MATCH: Final = "No saved result matches. Supply the original request and configuration."
_REMEDY: Final = " Supply a completed checkpoint or authorize ordinary resumption."
_FRESH: Final = "Offline recovery requires fresh inference." + _REMEDY
_FAILURES: Final = {
    "unbound": "Checkpoint identity mismatch. Restore the matching checkpoint.",
    "stage": "Required stage missing. Restore a complete supported checkpoint.",
    "unknown": "Unsupported stage. Use a compatible reader or checkpoint.",
    "corrupt": "Checkpoint integrity failure. Restore the verified bytes.",
    "pointer": "Damaged checkpoint pointer. Restore the verified pointer.",
    "missing": "Checkpoint object is missing. Restore the exact referenced object.",
    "text": _NO_MATCH,
}
_STAGES: Final = ["extract", "coverage", "verify", "repair", "reconcile", "edges"]
_JSON: Final = TypeAdapter(dict[str, object])


def _offline(
    reason: str = "", *, primary: bool = True, decisions: bool = False, routes: int = 0
) -> Measurement:
    return "checkpoint", {
        "diagnostic": reason,
        "scripted_sends": [] if primary else None,
        "decision_mode": decisions,
        "journals": False,
        "routes": routes,
    }


def _readers() -> tuple[Measurement, ...]:
    return tuple(
        (
            "checkpoint",
            {"mode": mode, "attempts": [], "command": ["python", "-E", "-s", "replay.py", mode]},
        )
        for mode in ("offline", "connected")
    )


def _execution(variant: str) -> Measurement:
    handlers = _STAGES.copy()
    attempts = ["extract", "coverage"]
    if variant == "ordinary":
        attempts.append("verify")
    if variant == "targeted":
        handlers = ["extract", "verify", "repair", "targeted-coverage", "reconcile", "edges"]
    if variant == "continuation":
        handlers = ["coverage-continuation", *_STAGES[2:]]
        attempts = ["coverage"]
    if variant in {"held", "both", "continuation"}:
        handlers.append("held-endpoints")
    if variant in {"focused", "both"}:
        handlers.append("focused-omissions")
        attempts.append("focused_omissions")
    return "execution", {"handlers": handlers, "attempts": attempts}


def _routes(*, multiple: bool) -> tuple[Measurement, ...]:
    quiet: dict[str, object] = {"primary": [], "extract": [], "verify": []}
    missing = _offline(_NO_MATCH, primary=multiple, routes=2 if multiple else 1)
    match = _offline(primary=multiple, routes=2 if multiple else 1)
    result: list[Measurement] = [
        (
            "routes",
            {
                "primary": ["coverage"] if multiple else ["coverage", "verify"],
                "extract": ["extract"],
                "verify": ["verify"] if multiple else [],
            },
        ),
        missing,
        ("context", quiet),
        match,
        ("match", quiet),
        missing,
        ("profile", quiet),
    ]
    result.extend(_readers())
    if not multiple:
        result.append(("ordinary", {**quiet, "extract": ["extract"]}))
    return tuple(result)


def _decisions() -> tuple[Measurement, ...]:
    active = _offline(primary=False, decisions=True)
    miss = _offline(_NO_MATCH, primary=False, decisions=True)
    disabled = _offline(_NO_MATCH, primary=False)
    quiet: dict[str, object] = {"attempts": []}
    return (
        ("capture", {"attempts": ["model", "model", "model", "decisions", "model"]}),
        miss,
        active,
        ("table", quiet),
        miss,
        active,
        ("aliases", quiet),
        active,
        ("active", quiet),
        disabled,
        ("disabled", quiet),
        active,
        ("restored", quiet),
        *_readers(),
    )


def _predictor() -> tuple[Measurement, ...]:
    match = _offline(primary=False)
    miss = _offline(_NO_MATCH, primary=False)
    incomplete = _offline(
        "Offline recovery cannot run the mention detector." + _REMEDY, primary=False
    )
    quiet: dict[str, object] = {"original": 0, "predictor": [], "sends": []}
    return (
        match,
        ("completed", quiet),
        miss,
        ("profile", quiet),
        miss,
        ("label", quiet),
        miss,
        ("order", quiet),
        match,
        ("restored", quiet),
        incomplete,
        ("intermediate", quiet),
        *_readers(),
        ("ordinary", {"predictor": 1, "sends": ["coverage", "verify"]}),
    )


def measurements(case: str) -> tuple[Measurement, ...]:
    """Describe each distinct operation, including the two fresh restored readers."""
    test, _, parameter = case.partition("[")
    variant = parameter.removesuffix("]")
    match test:
        case "test_handlers":
            return (_execution(variant),)
        case "test_staged_discovery_requires_quoted_evidence_and_replays":
            return (
                (
                    "execution",
                    {"handlers": _STAGES, "attempts": _STAGES[:3], "result": "lookup-code"},
                ),
            )
        case "test_discover_defaults_to_whole_question_review":
            return (
                (
                    "compact",
                    {
                        "attempts": ["schema-compact-draft", "schema-compact-repair"],
                        "failures": 0,
                        "replay": True,
                        "scopes": [["purpose"]],
                    },
                ),
            )
        case "test_coverage_resume":
            return (
                _offline(_FRESH),
                (
                    "interruption",
                    {
                        "handlers": _STAGES[:3],
                        "attempts": _STAGES[:2],
                        "command": [
                            "python",
                            "-E",
                            "-s",
                            "-m",
                            "tests.support.discovery.resume",
                            "<copy>",
                        ],
                        "resumed": {"handlers": _STAGES[2:], "attempts": ["verify"]},
                    },
                ),
            )
        case "test_late_offline_miss_cannot_publish_partial_work":
            return (_offline(_FRESH, primary=False),)
        case _:
            return _recovery(test, variant)


def _recovery(test: str, variant: str) -> tuple[Measurement, ...]:
    match test:
        case "test_journal_and_transposed_pointer":
            return (
                (
                    "journal",
                    {
                        "shared": ["extract", "coverage", "verify", "extract", "coverage"],
                        "clean": ["extract", "coverage"],
                    },
                ),
                _offline(),
                _offline(_FAILURES["unbound"]),
                _offline(),
                *_readers(),
            )
        case "test_pre_cut_checkpoint_is_never_reused":
            return (_offline(_NO_MATCH, primary=False),)
        case "test_completed_in_fresh_processes":
            return _readers()
        case (
            "test_lookup_refusal_and_restoration" | "test_request_identity" | "test_changed_request"
        ):
            if variant.startswith("invalid-"):
                variant = "unknown"
            reason = (
                _FAILURES[variant] if test == "test_lookup_refusal_and_restoration" else _NO_MATCH
            )
            return (_offline(), _offline(reason), _offline(), *_readers())
        case "test_active_route_refused_before_generation":
            route = "mention predictor" if variant == "predictor" else variant + " provider"
            return (
                (
                    "checkpoint",
                    {
                        "diagnostic": f"Active {route}. Disconnect it on the recovery copy.",
                        "generation": [],
                        "predictions": 0,
                        "sends": [],
                    },
                ),
            )
        case _:
            return _routes_and_providers(test, variant)


def _routes_and_providers(test: str, variant: str) -> tuple[Measurement, ...]:
    match test:
        case "test_routing":
            return _routes(multiple=variant == "primary-and-two")
        case "test_offline_decisions":
            return _decisions()
        case "test_predictor_recovery_and_resumption":
            return _predictor()
        case _:
            return ()


def _check_diagnostic(*, case: str, actual: object, expected: str) -> None:
    """Compare reason and action independently while ignoring case and punctuation."""
    if not isinstance(actual, str) or not actual.strip():
        raise ValueError("Incorrect measurement for " + case + ": missing diagnostic")
    reason, _, remedy = expected.partition(". ")
    words = re.findall(r"\w+", actual.casefold())
    why = re.findall(r"\w+", reason.casefold())
    if words[: len(why)] != why:
        raise ValueError("Incorrect measurement for " + case + ": refusal reason")
    if words[len(why) :] != re.findall(r"\w+", remedy.casefold()):
        raise ValueError("Incorrect measurement for " + case + ": corrective action")


def verify_measurements(*, case: str, actual: list[tuple[str, str]]) -> None:
    """Bind the contents and order of raw JUnit properties to the reviewed expectations."""
    expected = measurements(case)
    if len(actual) != len(expected):
        raise ValueError("Missing or repeated measurement: " + case)
    for (field, raw), (name, values) in zip(actual, expected, strict=True):
        data = _JSON.validate_json(raw)
        if field == "checkpoint":
            digest = data.pop("before", None)
            if (
                not isinstance(digest, str)
                or not re.fullmatch("[0-9a-f]{64}", digest)
                or data.pop("after", None) != digest
            ):
                raise ValueError("Mismatched checkpoint digests: " + case)
        if isinstance(diagnostic := values.get("diagnostic"), str) and diagnostic:
            _check_diagnostic(case=case, actual=data.get("diagnostic"), expected=diagnostic)
            data["diagnostic"] = diagnostic
        # Compare JSON scalars strictly, so true cannot stand in for one actual invocation.
        if field != name or json.dumps(data, sort_keys=True) != json.dumps(values, sort_keys=True):
            msg = f"Incorrect measurement for {case}: expected {name} with the required outcomes"
            raise ValueError(msg)
