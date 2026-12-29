"""Preflight the restricted development register and externally witnessed study plan."""

from __future__ import annotations

import re
from itertools import product
from typing import Annotated, Literal, Self

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from benchmarks.diagnostics.trace import INVENTORY, Arm, Artifact, BlindId, Digest, Text

_INITIAL_GRADERS = 2
_OPAQUE = re.compile("[a-f0-9]{24}")

type Category = Literal[
    "instructions", "roles", "review-example", "exception", "negative", "long-table", "ambiguity"
]
type Rate = Annotated[float, Field(gt=0, le=1)]
type Labels = Annotated[tuple[Text, ...], Field(min_length=1)]


def check_lineage(*, entries: tuple[tuple[str, tuple[str, ...]], ...]) -> None:
    """Check all family and ancestor names in an already expanded register."""
    known: dict[str, str] = {}
    for family, relatives in entries:
        for name in (family, *relatives):
            key = name.strip().casefold()
            if not key or known.setdefault(key, family) != family:
                raise ValueError("Unresolved family lineage overlap")


class Fixture(Artifact):
    """Private, exposed development entry. Independent regression slots are excluded."""

    family: Text
    variant: Text
    ancestry: Labels
    access: Labels
    recorded_at: PositiveInt
    rights: Text
    rights_verified: bool
    ancestry_verified: bool
    custodian: Text
    author: Text
    categories: tuple[Category, ...]
    source: Digest
    parser: Digest
    capture: Digest
    questions: Digest
    inputs: Digest
    expectations: Digest
    negative_probes: Digest
    split: Literal["development"]
    exposed: bool

    @model_validator(mode="after")
    def check_affirmations(self) -> Self:
        """Strict bool fields reject numeric substitutes before validating consent."""
        if not (self.rights_verified and self.ancestry_verified and self.exposed):
            raise ValueError("Missing permission, lineage or exposure record")
        return self


class Register(Artifact):
    """Restricted snapshot supplied by the custodian, never given to inference."""

    revision: Text
    entries: tuple[Fixture, ...]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Check registered relatives including historical exclusions before use."""
        check_lineage(
            entries=tuple(
                (item.family, (*item.ancestry, item.source, item.variant)) for item in self.entries
            )
        )
        if len({item.variant for item in self.entries}) != len(self.entries):
            raise ValueError("Repeated fixture")
        return self

    def exposed(self, family: str) -> tuple[str, ...]:
        """Exposure follows each relative, including the custodian and key authors."""
        return tuple(
            person
            for item in self.entries
            if item.family == family
            for person in (item.author, item.custodian, *item.access)
        )

    def redacted(self) -> tuple[tuple[str, str], ...]:
        """Only ordinal equivalence classes and development allocation leave custody."""
        families = sorted({item.family for item in self.entries})
        return tuple(
            (f"D{families.index(item.family) + 1:03}", "development") for item in self.entries
        )


class Limits(Artifact):
    """Inclusive per-task ceilings, counting selection, retries and every repair."""

    context_tokens: PositiveInt
    per_send_input: PositiveInt
    per_send_output: PositiveInt
    calls: PositiveInt
    input_tokens: PositiveInt
    output_tokens: PositiveInt
    input_bytes: PositiveInt
    output_bytes: PositiveInt
    deadline_s: PositiveInt
    spend_micro_usd: NonNegativeInt

    @model_validator(mode="after")
    def fit(self) -> Self:
        """Individual opportunities must fit the common context and assignment."""
        if (
            self.per_send_input + self.per_send_output > self.context_tokens
            or self.per_send_input > self.input_tokens
            or self.per_send_output > self.output_tokens
        ):
            raise ValueError("Inconsistent per-send allowance")
        return self


class Profile(Artifact):
    """One named route and exact revision common to the two arms."""

    name: Text
    route: Literal["hosted", "local"]
    endpoint: Text
    model: Text
    decoding: Text
    limits: Limits
    cost_basis: Text


class Rule(Artifact):
    """Study decisions have no connection to ordinary discovery options."""

    critical_omissions: Labels
    critical_reviewed_gaps: tuple[Text, ...]
    critical_errors: Labels
    checkpoint: Literal["automated handoff"]
    minimum_usable: Rate
    improvement: Rate
    noninferiority: Rate
    max_corrections: NonNegativeInt
    correction_s: PositiveInt
    active_s: PositiveInt
    elapsed_s: PositiveInt
    cost_delta_micro_usd: NonNegativeInt
    active_increase_s: NonNegativeInt
    elapsed_increase_s: NonNegativeInt
    interval: Literal["paired Hoeffding"]
    confidence: Annotated[float, Field(gt=0, lt=1)]
    half_width: Rate
    incomplete: Literal["retain and withhold"]
    tie: Literal["whole interval inside band"]
    stopping: Literal["fixed assignments, no enlargement"]
    family: Literal["all variants and repeats usable"]
    rationale: Text

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Do not silently expand the total time or approve an empty harm rule."""
        if (
            not self.correction_s <= self.active_s <= self.elapsed_s
            or "holiday exception" not in self.critical_omissions
        ):
            raise ValueError("Invalid clock or missing holiday exception veto")
        return self


class Task(Artifact):
    """One ordered assignment, before any results, including the independent reviewer."""

    variant: Text
    profile: Text
    arm: Arm
    reviewer: Text
    blind_id: BlindId


class Protocol(Artifact):
    """Precommit one cold pass per variant with no optional enlargement."""

    version: Text
    mode: Literal["synthetic", "live"]
    scope: Literal["end-to-end", "extraction-only"]
    subject: Digest
    build: Digest
    register_digest: Digest
    inventory: Digest
    methods: Digest
    schema_meaning: Digest
    task_and_tools: Digest
    rubric: Digest
    exclusions: Text
    rule: Rule
    profiles: tuple[Profile, Profile]
    tasks: tuple[Task, ...]
    qualified: Labels
    graders: Labels

    def verify_tasks(self, record: Register) -> None:
        """Require complete pairs in each profile with no remembered family answers."""
        items = {entry.variant: entry for entry in record.entries}
        profiles = {profile.name for profile in self.profiles}
        expected = set(product(items, profiles, ("open", "direct")))
        actual = {(task.variant, task.profile, task.arm) for task in self.tasks}
        if (
            not items
            or actual != expected
            or len(self.tasks) != len(expected)
            or len(profiles) != len(self.profiles)
            or {p.route for p in self.profiles} != {"hosted", "local"}
        ):
            raise ValueError("Unmatched study assignments")
        grading = {name.strip().casefold() for name in self.graders}
        if len(grading) < _INITIAL_GRADERS:
            raise ValueError("Require two distinct qualified initial graders")
        seen: set[tuple[str, str]] = set()
        blind: set[str] = set()
        for task in self.tasks:
            item = items[task.variant]
            identity = task.reviewer.strip().casefold()
            pair = (item.family, identity)
            excluded = {name.strip().casefold() for name in record.exposed(item.family)}
            if (
                task.blind_id in blind
                or not _OPAQUE.fullmatch(task.blind_id)
                or pair in seen
                or identity in grading
                or task.reviewer not in self.qualified
                or identity in excluded
                or len(grading - excluded) < _INITIAL_GRADERS
            ):
                raise ValueError("Invalid independent allocation")
            seen.add(pair)
            blind.add(task.blind_id)


class Approval(Artifact):
    """One role-specific external decision, including independent receipt chronology."""

    role: Literal["maintainer", "domain owner"]
    signer: Text
    plan: Digest
    signed_at: PositiveInt
    witnessed_at: PositiveInt
    receipt: Text


class Authority(Artifact):
    """Trusted host record obtained independently of the submitted plan and signatures."""

    mode: Literal["synthetic", "live"]
    maintainer: Text
    domain_owner: Text
    released: tuple[Approval, Approval]
    m06_register: Digest
    m11_protocol: Digest
    assignment_time: PositiveInt
    expires_at: PositiveInt
    reproduction: bool

    def verify(
        self,
        *,
        plan: Protocol,
        current: Register,
        approvals: tuple[Approval, ...],
        at: int,
        reproducing: bool = False,
    ) -> None:
        """Verify immediately before use under the custodian's revision lock."""
        if not self.assignment_time <= at < self.expires_at:
            raise PermissionError("Outside assigned session")
        if self.mode != plan.mode or (reproducing and not self.reproduction):
            raise PermissionError("Study scope unavailable")
        if current.digest() != self.m06_register or plan.register_digest != self.m06_register:
            raise PermissionError("Recheck rights, exposure and ancestry")
        if self.m11_protocol != plan.digest() or plan.inventory != INVENTORY.digest():
            raise PermissionError("Changed protocol or inventory")
        self._check_approvals(approvals, plan)
        if any(
            entry.recorded_at >= min(a.signed_at for a in approvals) for entry in current.entries
        ):
            raise PermissionError("Register must precede approval")
        categories = {category for entry in current.entries for category in entry.categories}
        if categories != {
            "instructions",
            "roles",
            "review-example",
            "exception",
            "negative",
            "long-table",
            "ambiguity",
        }:
            raise PermissionError("Incomplete diagnostic inventory")
        plan.verify_tasks(current)

    def _check_approvals(self, approvals: tuple[Approval, ...], plan: Protocol) -> None:
        if approvals != self.released or len({a.receipt for a in approvals}) != len(self.released):
            raise PermissionError("Missing or altered approval")
        expected = {"maintainer": self.maintainer, "domain owner": self.domain_owner}
        if {a.role: a.signer for a in approvals} != expected:
            raise PermissionError("Require both accountable roles")
        for approval in approvals:
            if (
                approval.plan != plan.digest()
                or not approval.signed_at <= approval.witnessed_at < self.assignment_time
            ):
                raise PermissionError("Unsealed or late decision")
