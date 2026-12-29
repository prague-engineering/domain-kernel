"""Reconcile a sealed assignment ledger offline. Never launch or select a method."""

from dataclasses import dataclass
from typing import Self

from pydantic import PositiveInt

from benchmarks.diagnostics.grading import Clock, Delivery, Panel, Summary, Vote, paired_interval
from benchmarks.diagnostics.protocol import Approval, Authority, Protocol, Register, Task
from benchmarks.diagnostics.recording import Conditions, Specification, Work
from benchmarks.diagnostics.trace import Arm, Artifact, Digest, Text, Trace


class Method(Artifact):
    """The host binds permitted SDK envelopes and required sends before assignment."""

    variant: Text
    arm: Arm
    stages: tuple[Specification, ...]
    required: tuple[Text, ...]
    probes: tuple[tuple[Text, Text, Digest], ...]


class Methods(Artifact):
    """Signed stage and input roster, shared across profiles."""

    items: tuple[Method, ...]


class Submission(Artifact):
    """Private join of a blind output, immutable initial judgments and independent receipts."""

    blind_id: Text
    observed_at: PositiveInt
    output_digest: Digest
    work: Work
    traces: tuple[Trace, ...]
    clock: Clock | None
    initial: tuple[Vote, ...]
    resolution: Vote | None


class Finding(Artifact):
    """Retain the reason for every withheld comparison and the delivery denominator."""

    delivery: Delivery
    limitations: tuple[Text, ...]


class ProfileReport(Artifact):
    """One named profile only. No selection, threshold tuning or cross-profile pooling."""

    profile: Text
    compact: Summary
    direct: Summary
    findings: tuple[Finding, ...]
    interval: tuple[float, float] | None

    @classmethod
    def from_rows(
        cls, *, profile: str, plan: Protocol, rows: tuple[tuple[Task, Finding], ...]
    ) -> Self:
        """Apply the precommitted stopping and missing-pair rule."""

        def summarize(arm: Arm) -> Summary:
            selected = tuple(finding.delivery for task, finding in rows if task.arm == arm)
            return Summary.measure(
                rule=plan.rule,
                assigned={row.blind_id: row.family for row in selected},
                results=selected,
            )

        compact = summarize("open")
        direct = summarize("direct")
        families = sorted({finding.delivery.family for _, finding in rows})
        interval = None
        if not any(finding.limitations for _, finding in rows):
            interval = paired_interval(
                differences=tuple(
                    int(family in compact.usable) - int(family in direct.usable)
                    for family in families
                ),
                rule=plan.rule,
            )
        return cls(
            profile=profile,
            compact=compact,
            direct=direct,
            findings=tuple(f for _, f in rows),
            interval=interval,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Study:
    """The host supplies authoritative custody, authorization and blind access records."""

    plan: Protocol
    authority: Authority
    approvals: tuple[Approval, ...]
    register: Register
    methods: Methods

    def preflight(self, *, at: int, reproducing: bool = False) -> None:
        """Check the latest host snapshot before using the affected assignments."""
        self.authority.verify(
            at=at,
            plan=self.plan,
            current=self.register,
            approvals=self.approvals,
            reproducing=reproducing,
        )
        required = {(task.variant, task.arm) for task in self.plan.tasks}
        actual = {(item.variant, item.arm) for item in self.methods.items}
        if (
            self.methods.digest() != self.plan.methods
            or required != actual
            or len(actual) != len(self.methods.items)
            or any(
                not item.probes
                or len(set(item.probes)) != len(item.probes)
                or not item.required
                or not set(item.required) <= {stage.stage for stage in item.stages}
                for item in self.methods.items
            )
        ):
            raise ValueError("Missing or altered methods")

    def reconcile(
        self, submissions: tuple[Submission, ...], *, reproducing: bool = False
    ) -> tuple[ProfileReport, ...]:
        """Join from the signed roster so an unreturned assignment cannot disappear."""
        self.preflight(at=self.authority.assignment_time, reproducing=reproducing)
        by_id = {row.blind_id: row for row in submissions}
        if len(by_id) != len(submissions) or not set(by_id) <= {
            task.blind_id for task in self.plan.tasks
        }:
            raise ValueError("Unexpected or duplicate submission")
        return tuple(
            ProfileReport.from_rows(
                profile=profile.name,
                plan=self.plan,
                rows=tuple(
                    (task, self._finding(task, index, by_id.get(task.blind_id)))
                    for index, task in enumerate(self.plan.tasks, 1)
                    if task.profile == profile.name
                ),
            )
            for profile in self.plan.profiles
        )

    def _finding(self, task: Task, index: int, submission: Submission | None) -> Finding:
        item = next(row for row in self.register.entries if row.variant == task.variant)
        if submission is None:
            return Finding(
                delivery=Delivery(
                    blind_id=task.blind_id,
                    family=item.family,
                    complete=False,
                    grade=None,
                    clock=None,
                    cost_micro_usd=None,
                ),
                limitations=("assignment missing",),
            )
        method = next(
            m for m in self.methods.items if (m.variant, m.arm) == (task.variant, task.arm)
        )
        profile = next(p for p in self.plan.profiles if p.name == task.profile)
        conditions = Conditions(
            profile=profile,
            evidence=item.source,
            questions=item.questions,
            schema_meaning=self.plan.schema_meaning,
            retrieval=item.capture,
            order=index,
            work="cold",
        )
        work = submission.work
        reasons = list(
            work.audit(
                expected=conditions,
                stages=method.stages,
                extraction_only=self.plan.scope == "extraction-only",
            )
        )
        if work.arm != task.arm or not set(method.required) <= {
            send.spec.stage for send in work.attempts if send.status == "returned" and send.raw
        }:
            reasons.append("wrong arm or missing required response")
        if not self.authority.assignment_time <= submission.observed_at < self.authority.expires_at:
            reasons.append("outside authorized session")
        witnessed = tuple(
            (t.key.question, t.key.observable, t.expected_digest()) for t in submission.traces
        )
        if witnessed != method.probes or any(
            (
                t.key.origin,
                t.key.arm,
                t.key.profile,
                t.key.family,
                t.key.variant,
                t.key.source,
                t.key.parser,
                t.key.capture,
            )
            != (
                self.plan.mode,
                task.arm,
                task.profile,
                item.family,
                item.variant,
                item.source,
                item.parser,
                item.capture,
            )
            or any(row.state not in ("observed", "not applicable") for row in t.rows)
            for t in submission.traces
        ):
            reasons.append("incomplete or unrelated observations")
        panel = Panel(
            blind_id=task.blind_id,
            output_digest=submission.output_digest,
            authors=(task.reviewer, item.author, item.custodian, *item.access),
            qualified=self.plan.graders,
            consequential=True,
            ambiguous=False,
        )
        try:
            grade = panel.resolve(
                initial=submission.initial,
                resolution=submission.resolution,
                after=submission.observed_at,
            )
        except ValueError:
            reasons.append("unresolved judgment")
            grade = None
        if submission.clock is None or submission.clock.completion_s is None:
            reasons.append("unfinished clock")
        return Finding(
            delivery=Delivery(
                blind_id=task.blind_id,
                family=item.family,
                grade=grade,
                clock=submission.clock,
                complete=not reasons,
                cost_micro_usd=work.cost_micro_usd,
            ),
            limitations=tuple(reasons),
        )
