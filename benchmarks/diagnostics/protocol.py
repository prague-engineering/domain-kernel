"""Preflight the restricted development register and externally witnessed study plan."""

from __future__ import annotations

from collections import Counter
from itertools import product
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from benchmarks.diagnostics.trace import (
    INVENTORY,
    Arm,
    Artifact,
    BlindId,
    Digest,
    Text,
    fingerprint,
)

if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

_FAMILIES = 6
_TRIALS = 3

type Category = Literal[
    "instructions", "roles", "review-example", "exception", "negative", "long-table", "ambiguity"
]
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
        """Drafts may await clearance. Exposure always follows the source."""
        if not self.exposed:
            raise ValueError("Missing exposure record")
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

    def plan_digest(self) -> str:
        """Freeze the actual inputs before approval. M06 separately seals both clearances."""
        flags = {"rights_verified", "ancestry_verified"}
        data = self.model_dump_json(exclude={"entries": {"__all__": flags}})
        return fingerprint(data.encode())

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
    """Technical gates apply to the automated handoff, outside ordinary SDK options."""

    critical_omissions: Labels
    critical_errors: Labels
    checkpoint: Literal["automated handoff"]
    max_repairs: Literal[1]
    uncertainty: Literal["retain and withhold"]
    stopping: Literal["fixed assignments, no enlargement"]
    rationale: Text


class Task(Artifact):
    """One position in the private manifest. Only the opaque ID leaves it for grading."""

    variant: Text
    profile: Text
    arm: Arm
    trial: Annotated[int, Field(ge=1, le=_TRIALS)]
    blind_id: BlindId

    def cell(self) -> tuple[str, str, int, Arm]:
        """Identify the assigned comparison independently of its opaque grading ID."""
        return self.variant, self.profile, self.trial, self.arm


class Protocol(Artifact):
    """One seal covers both the primary matrix and the separately authorized repeat."""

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
    reproduction: tuple[Task, ...]
    executor: Text
    verifier: Text
    graders: tuple[Text, Text]

    def verify_tasks(self, record: Register) -> None:
        """Small controls cannot claim matrix coverage or authorize live work."""
        items = {entry.variant: entry for entry in record.entries}
        profiles = {profile.name for profile in self.profiles}
        full = self.mode == "live" or bool(self.reproduction) or len(items) > 1
        roles = {name.strip().casefold() for name in (self.executor, self.verifier, *self.graders)}
        exposed = {
            name.strip().casefold()
            for item in items.values()
            for name in record.exposed(item.family)
        }
        all_tasks = self.tasks + self.reproduction
        if (
            len(roles) != len(self.graders) + 2
            or roles & exposed
            or len({t.blind_id for t in all_tasks}) != len(all_tasks)
        ):
            raise ValueError("Invalid independent allocation")
        categories = {c for entry in items.values() for c in entry.categories}
        if (
            not items
            or len(profiles) != len(self.profiles)
            or {p.route for p in self.profiles} != {"hosted", "local"}
            or categories.difference({"review-example"})
            != {"instructions", "roles", "exception", "negative", "long-table", "ambiguity"}
            or (
                full
                and (
                    len(items) != _FAMILIES
                    or len({e.family.strip().casefold() for e in items.values()}) != _FAMILIES
                    or any(len(e.categories) != 1 for e in items.values())
                )
            )
        ):
            raise ValueError("Unmatched families, diagnostic categories or profiles")
        expected = set(
            product(items, profiles, range(1, (_TRIALS if full else 1) + 1), ("open", "direct"))
        )
        self._check(self.tasks, expected, balanced=full)
        if full:
            subset = {(t.variant, t.trial) for t in self.reproduction}
            if not subset or not {t.cell() for t in self.reproduction} <= expected:
                raise ValueError("Invalid reproduction subset")
            cells = {(v, p, n, a) for v, n in subset for p in profiles for a in ("open", "direct")}
            self._check(self.reproduction, cells, balanced=True)

    @staticmethod
    def _check(
        tasks: tuple[Task, ...], expected: AbstractSet[tuple[str, str, int, str]], *, balanced: bool
    ) -> None:
        if len(tasks) != len(expected) or {t.cell() for t in tasks} != expected:
            raise ValueError("Unmatched study assignments")
        first: dict[tuple[str, str, int], str] = {}
        for task in tasks:
            _ = first.setdefault((task.variant, task.profile, task.trial), task.arm)
        orders = Counter((p, a) for (_, p, _), a in first.items())
        if balanced and any(orders[p, "open"] != orders[p, "direct"] for _, p, _ in first):
            raise ValueError("Unbalanced method order")


class Approval(Artifact):
    """One maintainer decision compared with the host's prospective receipt."""

    signer: Text
    plan: Digest
    signed_at: PositiveInt
    witnessed_at: PositiveInt
    receipt: Text


class Authority(Artifact):
    """External evidence under the register lock. No launch or signing capability."""

    mode: Literal["synthetic", "live"]
    maintainer: Text
    released: tuple[Approval]
    m06_register: Digest
    m11_protocol: Digest
    assignment_time: PositiveInt
    expires_at: PositiveInt
    reproduction: bool
    prior_attempts: tuple[Text, ...]
    operator: Text
    m11_receipt: Text

    def verify(
        self,
        *,
        plan: Protocol,
        current: Register,
        approvals: tuple[Approval, ...],
        at: int,
        reproducing: bool = False,
    ) -> None:
        """Check immediacy and separate session authority before each use."""
        if not self.assignment_time <= at < self.expires_at:
            raise PermissionError("Outside assigned session")
        if (
            self.mode != plan.mode
            or not self.m11_receipt.strip()
            or self.operator != (plan.verifier if reproducing else plan.executor)
            or reproducing != self.reproduction
            or (reproducing and (not self.prior_attempts or not plan.reproduction))
        ):
            raise PermissionError("Study scope unavailable")
        if (
            current.digest() != self.m06_register
            or plan.register_digest != current.plan_digest()
            or any(
                not (e.rights_verified and e.ancestry_verified and e.exposed)
                for e in current.entries
            )
        ):
            raise PermissionError("Recheck rights, exposure and ancestry")
        if self.m11_protocol != plan.digest() or plan.inventory != INVENTORY.digest():
            raise PermissionError("Changed protocol or inventory")
        if approvals != self.released or len(approvals) != 1:
            raise PermissionError("Missing or altered approval")
        approval = approvals[0]
        if (
            approval.signer != self.maintainer
            or approval.plan != plan.digest()
            or not approval.signed_at <= approval.witnessed_at < self.assignment_time
            or any(e.recorded_at >= approval.signed_at for e in current.entries)
        ):
            raise PermissionError("Unsealed or late approval")
        plan.verify_tasks(current)
