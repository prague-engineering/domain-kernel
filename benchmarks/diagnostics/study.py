"""Reconcile a sealed assignment ledger offline. Never launch or select a method."""

import json
from collections import Counter
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import NonNegativeInt, PositiveInt

from benchmarks.diagnostics import metrics as scoring
from benchmarks.diagnostics.grading import (
    Assessment,
    CheckContext,
    Clock,
    Delivery,
    Review,
    Summary,
    Vote,
    reconcile_checks,
)
from benchmarks.diagnostics.observations import Diagnostic, EditMark, inspect_trace, receipts
from benchmarks.diagnostics.parity import Material, repair_questions
from benchmarks.diagnostics.protocol import (
    Approval,
    Authority,
    Fixture,
    Limits,
    Protocol,
    Register,
    Rule,
    Task,
)
from benchmarks.diagnostics.reconstruction import Reconstruction, checkpoint_targets
from benchmarks.diagnostics.recording import Conditions, Specification, Terminal, Work
from benchmarks.diagnostics.trace import (
    Arm,
    Artifact,
    BlindId,
    Digest,
    Stage,
    Text,
    Trace,
    fingerprint,
)
from benchmarks.diagnostics.views import Kind, Link, Outputs


class Method(Artifact):
    """The host binds permitted SDK envelopes and required sends before assignment."""

    variant: Text
    arm: Arm
    stages: tuple[Specification, ...]
    required: tuple[Text, ...]
    probes: tuple[tuple[Text, Text, Digest], ...]
    kinds: tuple[Kind, ...]
    negative_probes: Digest
    reference: scoring.Reference | None = None

    def expectation_pin(self) -> str:
        """Both arms must agree with the independently frozen observable key."""
        return fingerprint(
            json.dumps(
                (self.probes, self.kinds, self.reference.digest() if self.reference else None),
                separators=(",", ":"),
            ).encode()
        )

    def keyed(self) -> bool:
        """Bind each canonical value to the same question, probe and kind in both arms."""
        return (
            self.reference is not None
            and self.probes
            == tuple(
                (
                    t.question,
                    t.id,
                    fingerprint(
                        json.dumps((t.meaning,), ensure_ascii=False, separators=(",", ":")).encode()
                    ),
                )
                for t in self.reference.targets
            )
            and self.kinds
            == tuple(
                "clarification" if t.disposition == "clarification" else t.kind
                for t in self.reference.targets
            )
        )

    def has_required(self, work: Work) -> bool:
        """Check pass identity and order. A failed edit can leave a real handoff."""
        stages = tuple(send.stage for send in work.final_attempts())
        return tuple(stage for stage in stages if stage in self.required) == self.required


class Methods(Artifact):
    """Signed stage and input roster, shared across profiles."""

    items: tuple[Method, ...]
    materials: tuple[Material, ...]

    def verify(self, plan: Protocol, register: Register) -> None:
        """Validate a proposed allocation without conferring execution authority."""
        originals = {item.variant: item for item in register.entries}
        sources = {item.variant: item for item in self.materials}
        if (
            originals.keys() != sources.keys()
            or len(sources) != len(self.materials)
            or any(
                sources[key].digest() != item.inputs
                or sources[key].question_pin() != item.questions
                for key, item in originals.items()
            )
        ):
            raise ValueError("Missing or altered common inputs")
        pins = {
            entry.variant: (entry.expectations, entry.negative_probes) for entry in register.entries
        }
        required = {(task.variant, task.arm) for task in plan.tasks}
        actual = {(item.variant, item.arm) for item in self.items}
        if (
            self.digest() != plan.methods
            or required != actual
            or len(actual) != len(self.items)
            or any(
                not item.probes
                or ((plan.mode == "live" or item.reference is not None) and not item.keyed())
                or len({o for _, o, _ in item.probes}) != len(item.probes)
                or len(item.kinds) != len(item.probes)
                or len({(q, o) for q, o, _ in item.probes}) != len(item.probes)
                or (item.expectation_pin(), item.negative_probes) != pins.get(item.variant)
                or len(set(item.stages)) != len(item.stages)
                or len(set(item.required)) != len(item.required)
                or not item.required
                or not {_provider(stage) for stage in item.required}
                <= {stage.stage for stage in item.stages}
                or {q for q, _, _ in item.probes} != {q.id for q in sources[item.variant].questions}
                for item in self.items
            )
        ):
            raise ValueError("Missing or altered methods")


class Answer(Artifact):
    """Common semantic checkpoints only. No path, model, stage or clock metadata."""

    question: Text
    observable: Text
    handoff: tuple[Text, ...] | None
    reviewed: tuple[Text, ...] | None
    reopened: tuple[Text, ...] | None

    @classmethod
    def from_trace(cls, trace: Trace) -> Self:
        """Show the same three readings in both arms without exposing the method."""
        values = {
            r.stage: r.reading.value for r in trace.rows if r.reading and r.state == "observed"
        }
        checkpoint = Stage.RECONCILED if trace.key.arm == "open" else Stage.NORMALIZED
        return cls(
            question=trace.key.question,
            observable=trace.key.observable,
            handoff=values.get(checkpoint),
            reviewed=values.get(Stage.REVIEWED),
            reopened=values.get(Stage.REOPENED),
        )


class BlindPacket(Artifact):
    """A custodian must also inspect free text for method disclosures before release."""

    blind_id: BlindId
    answers: tuple[Answer, ...]
    outputs: Outputs


class Submission(Artifact):
    """Private join of a blind output, immutable initial judgments and independent receipts."""

    blind_id: BlindId
    observed_at: PositiveInt
    output_digest: Digest
    work: Work
    outputs: Outputs
    traces: tuple[Trace, ...]
    clock: Clock | None
    initial: tuple[Vote, ...]
    resolution: Vote | None

    def _answers(self) -> tuple[Answer, ...]:
        return tuple(Answer.from_trace(t) for t in self.traces)

    def packet(self) -> BlindPacket:
        """Project the original, corrected and reopened answers for blind review."""
        return BlindPacket(
            blind_id=self.blind_id,
            answers=self._answers(),
            outputs=self.outputs.for_grading(),
        )

    def measurement_issues(self, conditions: Conditions) -> tuple[str, ...]:
        """Retain incomplete consumption and missing semantic or clock evidence."""
        reasons = list(self.work.consumption_issues(conditions))
        if any(
            row.state not in ("observed", "not applicable")
            for trace in self.traces
            for row in trace.rows
        ):
            reasons.append("incomplete observations")
        if self.clock is None or self.clock.completion_s is None:
            reasons.append("unfinished clock")
        return tuple(reasons)

    def changed_by_reviewer(self) -> bool:
        """Detect a later change without replacing the original automated answer."""
        if (
            self.outputs.handoff
            and self.outputs.reviewed
            and not self.outputs.handoff.same_model(self.outputs.reviewed)
        ):
            return True
        return any(
            answer.handoff is not None
            and answer.reviewed is not None
            and answer.handoff != answer.reviewed
            for answer in self._answers()
        )

    def _omissions(self, answers: tuple[Answer, ...]) -> set[str]:
        return {
            a.observable
            for a, t in zip(answers, self.traces, strict=True)
            if t.expected and a.handoff == ()
        }

    def critical_changes(
        self, agreed: Assessment, rule: Rule, conflicts: frozenset[tuple[str, Stage]]
    ) -> int:
        """Count independently confirmed harms even if another checkpoint is unavailable."""
        handoff = Stage.RECONCILED if self.work.arm == "open" else Stage.NORMALIZED
        omitted = self._omissions(self._answers()) - {
            name for name, stage in conflicts if stage == handoff
        }
        return (
            len(set(agreed.omitted).intersection(omitted, rule.critical_omissions))
            + len(set(agreed.critical).intersection(rule.critical_errors))
            + int(agreed.integrity_regression)
            + int(agreed.unsupported_consequential)
        )

    def verify_assessment(self, grade: Assessment, rule: Rule) -> None:
        """Missing required answers must agree with the confirmed, signed labels."""
        answers = self._answers()
        omitted = self._omissions(answers)
        gaps = {
            a.observable
            for a, t in zip(answers, self.traces, strict=True)
            if (a.reviewed is not None and a.reviewed != t.expected)
            or (a.reopened is not None and a.reopened != t.expected)
        }
        names = {a.observable for a in answers}
        if (
            set(grade.omitted) != omitted
            or not set(grade.critical) <= set(rule.critical_errors)
            or not gaps <= set(grade.reviewed_gaps) <= names
        ):
            raise ValueError("Unrecognized or contradictory judgment")

    def evidence_digest(self) -> str:
        """Private commitment to the exact artifact issued for grading, before votes."""
        return fingerprint(self.model_dump_json(exclude={"initial", "resolution"}).encode())


@dataclass(frozen=True, slots=True)
class _Projection:
    """Check each observation against its own indexed output and independent marks."""

    targets: dict[Stage, dict[tuple[Kind, int], str]]
    links: tuple[Link, ...]
    method: Method

    def supports(self, trace: Trace, stage: Stage, values: tuple[str, ...]) -> bool:
        actual = self.targets.get(stage)
        if actual is None:
            return False
        key = (trace.key.question, trace.key.observable)
        kinds = {
            (q, name): kind
            for (q, name, _), kind in zip(self.method.probes, self.method.kinds, strict=True)
        }
        candidates = tuple(m for m in self.links if m.stage == stage)
        marks = tuple(m for m in candidates if (m.question, m.observable) == key)
        if tuple(m.value for m in marks) != values:
            return False
        alternatives = {
            phrase
            for target in (self.method.reference.targets if self.method.reference else ())
            if (target.question, target.id) == key
            for phrase in target.alternatives
        }
        if not values:
            # Missing marks alone cannot witness absence in a nonempty answer.
            accounted = {
                (m.kind, m.position)
                for m in candidates
                if kinds.get((m.question, m.observable)) == m.kind
                and actual.get((m.kind, m.position)) == m.quote
            }
            return accounted == actual.keys() and not set(actual.values()).intersection(
                (*trace.expected, *alternatives)
            )
        return all(
            m.kind == kinds.get(key)
            and actual.get((m.kind, m.position)) == m.quote
            and (
                m.quote == m.value
                or m.equivalence_basis is not None
                or (m.value in trace.expected and m.quote in alternatives)
            )
            for m in marks
        )

    def gaps(self, trace: Trace, review: Review | None) -> frozenset[Stage]:
        handoff = Stage.RECONCILED if self.method.arm == "open" else Stage.NORMALIZED
        late = (Stage.REVIEWED, Stage.REOPENED)
        disputed = review is not None and ("reviewed_gaps", trace.key.observable) in review.pending
        return frozenset(
            row.stage
            for row in trace.rows
            if row.state == "observed"
            and row.reading
            and row.stage in (Stage.RAW, handoff, *late)
            and (
                (disputed and row.stage in late)
                or not self.supports(trace, row.stage, row.reading.value)
            )
        )


class Witness(Artifact):
    """Independent host copy of start, qualification, observations and sealed judgments."""

    blind_id: BlindId
    plan: Digest
    subject: Digest
    build: Digest
    inputs: Digest
    negative_probes: Digest
    reconstruction: Reconstruction | None
    checked: Assessment | None
    answers: tuple[Text | None, ...] = ()
    rejected_edit: Digest | None = None
    decision: Digest | None
    attempt_ids: tuple[Text, ...]
    links: tuple[Link, ...]
    edits: tuple[EditMark, ...]
    effective_limits: Limits
    started_at: PositiveInt
    stopped_at: PositiveInt
    handoff_ns: NonNegativeInt | None
    screened_at: PositiveInt | None
    quotations_match: bool | None
    task_and_tools: Digest
    packet: Digest
    submission: Digest

    def matches(
        self, *, plan: Protocol, item: Fixture, submission: Submission, authority: Authority
    ) -> bool:
        """Compare a submitted record to the independent host copy."""
        return (
            self.plan == plan.digest()
            and self.subject == plan.subject
            and self.build == plan.build
            and self.inputs == item.inputs
            and self.task_and_tools == plan.task_and_tools
            and self.reconstruction is not None
            and self.reconstruction.same_output(work=submission.work, outputs=submission.outputs)
            and len(self.attempt_ids) == len(submission.work.attempts)
            and self.packet == submission.output_digest == submission.packet().digest()
            and self.negative_probes == item.negative_probes
            and self.submission == submission.digest()
            and authority.assignment_time
            <= self.started_at
            <= self.stopped_at
            <= submission.observed_at
            < authority.expires_at
        )

    def conflicts(self, submission: Submission) -> frozenset[tuple[str, Stage]]:
        """A simultaneous positive mark cannot confirm absence at the same checkpoint."""
        marked = {(link.question, link.observable, link.stage) for link in self.links}
        targets = checkpoint_targets(submission.work, submission.outputs)
        handoff = Stage.RECONCILED if submission.work.arm == "open" else Stage.NORMALIZED
        return frozenset(
            (t.key.observable, row.stage)
            for t in submission.traces
            for row in t.rows
            if row.stage in (handoff, Stage.REVIEWED, Stage.REOPENED)
            and row.state == "observed"
            and row.reading
            and not row.reading.value
            and (
                (t.key.question, t.key.observable, row.stage) in marked
                or not set(t.expected).isdisjoint(targets.get(row.stage, {}).values())
            )
        )

    def covers(self, submission: Submission, method: Method) -> bool:
        """Test the item links independently of a sealed judgment of harm."""
        kinds: dict[tuple[str, str], Kind] = {
            (q, o): kind for (q, o, _), kind in zip(method.probes, method.kinds, strict=True)
        }
        return (
            self.reconstruction is not None
            and self.reconstruction.supports(
                work=submission.work,
                traces=submission.traces,
                links=self.links,
                outputs=submission.outputs,
            )
            and submission.outputs.coverage(
                handoff=Stage.RECONCILED if method.arm == "open" else Stage.NORMALIZED,
                links=self.links,
                kinds=kinds,
                proposal_only=method.reference is not None
                and all(
                    a.reviewed is None and a.reopened is None for a in submission.packet().answers
                ),
            )
        )

    def diagnostics(
        self, submission: Submission, review: Review | None, rule: Rule, method: Method
    ) -> tuple[Diagnostic, ...]:
        """Retain disputed observations for inspection without confirming them."""
        sends = (
            receipts(submission.work) if submission.work.transport_identities is not None else {}
        )
        projection = _Projection(
            checkpoint_targets(submission.work, submission.outputs), self.links, method
        )
        roster = frozenset(name for _, name, _ in method.probes)
        result: list[Diagnostic] = []
        for trace, answer in zip(submission.traces, submission.packet().answers, strict=True):
            diagnostic = inspect_trace(
                trace,
                sends=sends,
                edits=self.edits,
                rejected=self.rejected_edit
                if self.reconstruction
                and not self.reconstruction.complete
                and submission.work.terminal == "incomplete"
                else None,
                duration_ns=(self.stopped_at - self.started_at) * 1_000_000_000,
            )
            name = trace.key.observable
            gaps = projection.gaps(trace, review)
            confirmed = (
                review is not None
                and review.settled(name, roster)
                and (name in review.confirmed.omitted)
                == (answer.handoff == () and bool(trace.expected))
            )
            diagnostic = diagnostic.reconcile(
                trace, gaps, confirmed=confirmed, critical=name in rule.critical_omissions
            )
            result.append(diagnostic)
        return tuple(result)

    def measurement_issues(self, submission: Submission) -> tuple[str, ...]:
        """Do not erase a verified critical finding when work telemetry is incomplete."""
        reasons: list[str] = []
        duration = self.stopped_at - self.started_at
        if (
            submission.clock is None
            or submission.clock.stop_s != duration
            or submission.work.elapsed_ns > duration * 1_000_000_000
        ):
            reasons.append("unverified task duration")
        if duration > self.effective_limits.deadline_s:
            reasons.append("exceeded task deadline")
        if (
            self.handoff_ns is None
            or not submission.work.elapsed_ns <= self.handoff_ns <= duration * 1_000_000_000
        ):
            reasons.append("unverified handoff timing")
        if any(
            row.reading is not None
            and row.reading.elapsed_ns is not None
            and row.reading.elapsed_ns > duration * 1_000_000_000
            for trace in submission.traces
            for row in trace.rows
        ):
            reasons.append("stage exceeds task duration")
        if self.quotations_match is not True:
            reasons.append("unverified literal quotations")
        if self.effective_limits != submission.work.conditions.profile.limits:
            reasons.append("unverified effective limits")
        if self.reconstruction and not self.reconstruction.complete:
            reasons.append("incomplete SDK reconstruction")
        return tuple(reasons)


class Ledger(Artifact):
    """Sealed private observations, bound to one manifest and one external grant."""

    version: Literal["diagnostic.ledger.v2"] = "diagnostic.ledger.v2"
    plan: Digest
    grant: Text
    reproduction: bool
    submissions: tuple[Submission, ...]
    witnesses: tuple[Witness, ...]


class Finding(Artifact):
    """Retain the reason for every withheld comparison and the delivery denominator."""

    task: Task
    delivery: Delivery
    category: Text
    handoff_success: bool | None = None
    completed: bool = False
    matched: bool = False
    successful: bool = False
    metrics: dict[str, float | None]
    checkpoints: dict[str, scoring.Snapshot]
    terminal: Terminal | None
    reason: Text
    limitations: tuple[Text, ...]
    diagnostics: tuple[Diagnostic, ...] = ()

    def comparable(self, metric: str) -> bool:
        """Never subtract partial stage counts from a different set of observations."""
        if not self.matched:
            return False
        name, _, field = metric.partition(".")
        if field not in ("required", "recovered", "fixes", "regressions"):
            return True
        stages = {Stage(name)}
        if field in ("fixes", "regressions"):
            stages.add(Stage.NORMALIZED if name == Stage.AUTOMATED else Stage.AUTOMATED)
        return all(d.confirmed and stages.isdisjoint(d.gaps) for d in self.diagnostics)


class ProfileReport(Artifact):
    """Descriptive results only. Keep the two method denominators separate."""

    origin: Literal["synthetic", "live"]
    protocol: Digest
    profile: Text
    compact: Summary
    direct: Summary
    findings: tuple[Finding, ...]
    limitations: tuple[Text, ...]

    def series(self) -> tuple[scoring.Series, ...]:
        """Summarize within this profile only, including assignments without a return."""
        rows = self.findings
        groups: dict[tuple[str, Arm], list[Finding]] = {}
        for row in rows:
            groups.setdefault((row.delivery.family, row.task.arm), []).append(row)
        result: list[scoring.Series] = []
        for (family, arm), members in groups.items():
            fields = {key for r in rows for key in r.metrics}
            result.append(
                scoring.Series(
                    family=family,
                    arm=arm,
                    category=members[0].category,
                    successes=scoring.Count(
                        hits=sum(r.successful for r in members), total=len(members)
                    ),
                    completed=scoring.Count(
                        hits=sum(r.completed for r in members), total=len(members)
                    ),
                    metrics={
                        k: scoring.Span.measure(tuple(r.metrics.get(k) for r in members))
                        for k in sorted(fields)
                    },
                )
            )
        return tuple(result)

    def pairs(self) -> tuple[scoring.Pair, ...]:
        """A missing or invalid observation cannot support a comparative difference."""
        rows = self.findings
        cells = {(r.task.variant, r.task.trial, r.task.arm): r for r in rows}
        result: list[scoring.Pair] = []
        for (variant, trial, arm), a in cells.items():
            if arm == "direct":
                continue
            b = cells[variant, trial, "direct"]
            values: dict[str, float | None] = {}
            for key in sorted(a.metrics.keys() | b.metrics.keys()):
                x, y = a.metrics.get(key), b.metrics.get(key)
                values[key] = (
                    y - x
                    if x is not None and y is not None and a.comparable(key) and b.comparable(key)
                    else None
                )
            result.append(scoring.Pair(family=a.delivery.family, trial=trial, difference=values))
        return tuple(result)

    def ranking(self) -> tuple[tuple[str, int], ...]:
        """Order by worst witnessed severity, distinct families, then stage name."""
        groups: dict[str, set[str]] = {}
        severity: dict[str, int] = {}
        for finding in self.findings:
            for d in finding.diagnostics:
                if d.confirmed:
                    for loss in d.losses:
                        if loss.exact:
                            groups.setdefault(loss.by, set()).add(finding.delivery.family)
                            severity[loss.by] = min(
                                severity.get(loss.by, 2),
                                ("critical", "major", "minor").index(d.severity),
                            )
        return tuple(
            (stage, len(groups[stage]))
            for stage in sorted(groups, key=lambda k: (severity[k], -len(groups[k]), k))
        )

    @classmethod
    def from_rows(
        cls, *, profile: str, plan: Protocol, rows: tuple[tuple[Task, Finding], ...]
    ) -> Self:
        """Only all successful repeats earn a successful family result."""

        def summarize(arm: Arm) -> Summary:
            selected = tuple(finding.delivery for task, finding in rows if task.arm == arm)
            return Summary.measure(
                rule=plan.rule, assigned={r.blind_id: r.family for r in selected}, results=selected
            )

        compact, direct = summarize("open"), summarize("direct")
        issues: list[str] = []
        if compact.vetoed or direct.vetoed:
            issues.append("critical veto")
        if compact.missing or direct.missing:
            issues.append("incomplete pairs")
        return cls(
            origin=plan.mode,
            protocol=plan.digest(),
            profile=profile,
            compact=compact,
            direct=direct,
            findings=tuple(f for _, f in rows),
            limitations=tuple(issues),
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
        self.methods.verify(self.plan, self.register)

    def replay(self, *, payload: bytes, expected_digest: str) -> tuple[ProfileReport, ...]:
        """An independent custodian supplies the expected seal. This performs no discovery."""
        if fingerprint(payload) != expected_digest:
            raise ValueError("Changed ledger")
        ledger = Ledger.model_validate_json(payload)
        if (
            ledger.digest() != expected_digest
            or ledger.plan != self.plan.digest()
            or ledger.grant != self.authority.m11_receipt
        ):
            raise ValueError("Unbound or noncanonical ledger")
        return self.reconcile(
            ledger.submissions, witnesses=ledger.witnesses, reproducing=ledger.reproduction
        )

    def reconcile(
        self,
        submissions: tuple[Submission, ...],
        *,
        witnesses: tuple[Witness, ...] = (),
        reproducing: bool = False,
    ) -> tuple[ProfileReport, ...]:
        """Join from the signed roster so an unreturned assignment cannot disappear."""
        self.preflight(at=self.authority.assignment_time, reproducing=reproducing)
        tasks = self.plan.reproduction if reproducing else self.plan.tasks
        by_id = {row.blind_id: row for row in submissions}
        verified = {receipt.blind_id: receipt for receipt in witnesses}
        if len(verified) != len(witnesses) or not verified.keys() <= {
            task.blind_id for task in tasks
        }:
            raise ValueError("Unexpected or duplicate receipt")
        if len(by_id) != len(submissions) or not set(by_id) <= {task.blind_id for task in tasks}:
            raise ValueError("Unexpected or duplicate submission")
        identities = Counter(i for w in witnesses for i in w.attempt_ids)
        identities.update(self.authority.prior_attempts)
        if self.plan.mode == "live":
            for row in submissions:
                for attempt in row.work.attempts:
                    if attempt.provider_receipt is not None:
                        profile_name = row.work.conditions.profile.name
                        key = f"provider/{profile_name}/{attempt.provider_receipt}"
                        if identities[key]:
                            raise ValueError("Repeated provider receipt")
                        identities[key] += 1
        if any(identities[i] > 1 for w in witnesses for i in w.attempt_ids):
            raise ValueError("Repeated attempt or replay")
        conflicts = self._out_of_order(verified, tasks)
        return tuple(
            ProfileReport.from_rows(
                profile=profile.name,
                plan=self.plan,
                rows=tuple(
                    (
                        task,
                        self._finding(
                            task,
                            index,
                            by_id.get(task.blind_id),
                            verified.get(task.blind_id),
                            ordered=task.blind_id not in conflicts,
                        ),
                    )
                    for index, task in enumerate(tasks, 1)
                    if task.profile == profile.name
                ),
            )
            for profile in self.plan.profiles
        )

    def _out_of_order(self, verified: dict[str, Witness], tasks: tuple[Task, ...]) -> set[str]:
        """One serial assignment at a time in the signed order, within and across profiles."""
        sequence = [verified[task.blind_id] for task in tasks if task.blind_id in verified]
        conflicts: set[str] = set()
        for i, current in enumerate(sequence):
            for prior in sequence[:i]:
                if current.started_at < prior.stopped_at:
                    conflicts.update((current.blind_id, prior.blind_id))
        return conflicts

    def _finding(
        self,
        task: Task,
        index: int,
        submission: Submission | None,
        receipt: Witness | None,
        *,
        ordered: bool,
    ) -> Finding:
        item = next(row for row in self.register.entries if row.variant == task.variant)
        if submission is None:
            return Finding(
                task=task,
                category=item.categories[0],
                metrics=_resources(None),
                checkpoints={},
                delivery=Delivery(
                    blind_id=task.blind_id,
                    family=item.family,
                    complete=False,
                    grade=None,
                    clock=None,
                    cost_micro_usd=None,
                ),
                terminal=None,
                reason="assignment missing",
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
        reasons = self._binding(submission, receipt, item, method, conditions)
        # A missing stage reading cannot undo a separately witnessed handoff.
        # The independent rebuild already checked the actual sequence of exchanges.
        attributable = not reasons
        if len(submission.traces) != len(method.probes):
            reasons.append("incomplete observable roster")
        covered = attributable and receipt is not None and receipt.covers(submission, method)
        if not covered:
            reasons.append("unverified or uncovered model output")
        review, grade, critical = self._assess(
            submission, receipt if attributable else None, item, covered=covered
        )
        if grade is None and attributable:
            reasons.append("unresolved judgment")
        diagnostics = (
            receipt.diagnostics(submission, review, self.plan.rule, method)
            if receipt and attributable
            else ()
        )
        reasons.extend(
            self._limitations(
                submission, receipt, conditions, ordered=ordered, diagnostics=diagnostics
            )
        )
        scores = _scores(submission, method, receipt, item, diagnostics)
        measured = _measures(submission, diagnostics, scores)
        measured["veto"] = int(bool(critical)) if critical is not None else None
        measured["critical_changes"] = critical
        matched = (
            attributable
            and ordered
            and not work.consumption_issues(conditions)
            and submission.clock is not None
            and submission.clock.end == "complete"
            and receipt is not None
            and not receipt.measurement_issues(submission)
            and recorded_path(work=work, traces=submission.traces)
        )
        decision = (
            review.confirmed
            if review and not review.invalid_resolution and not review.pending
            else None
        )
        handoff = (
            _handoff(submission, method, receipt, decision, scores.get("handoff"))
            if matched
            else None
        )
        if method.reference:
            if handoff is None:
                reasons.append("missing handoff or consumer probe")
            if set(scores) != {"handoff", "reviewed", "reopened"}:
                reasons.append("incomplete checkpoint evidence")
        delivery = Delivery(
            blind_id=task.blind_id,
            family=item.family,
            grade=grade,
            confirmed_harm=bool(critical),
            semantic_success=method.reference is None
            or (handoff is True and all(score.successful() for score in scores.values())),
            clock=submission.clock,
            complete=not reasons,
            failed=work.terminal in {"failed", "incomplete", "ineligible"}
            or (bool(work.attempts) and not work.finished_stages())
            or (submission.clock is not None and submission.clock.end != "complete"),
            cost_micro_usd=work.cost_micro_usd,
        )
        return Finding(
            task=task,
            category=item.categories[0],
            metrics=measured,
            checkpoints=scores,
            handoff_success=handoff,
            completed=work.terminal == "complete"
            and work.finished_stages()
            and submission.clock is not None
            and submission.clock.end == "complete"
            and attributable
            and ordered,
            matched=matched,
            successful=delivery.successful(self.plan.rule),
            delivery=delivery,
            terminal=work.terminal,
            reason=work.reason,
            diagnostics=diagnostics,
            limitations=tuple(reasons),
        )

    def _binding(
        self,
        submission: Submission,
        receipt: Witness | None,
        item: Fixture,
        method: Method,
        conditions: Conditions,
    ) -> list[str]:
        task = next(
            t for t in self.plan.tasks + self.plan.reproduction if t.blind_id == submission.blind_id
        )
        work = submission.work
        reasons = list(
            work.binding_issues(
                expected=conditions,
                stages=method.stages,
                reconstruction=receipt.reconstruction if receipt else None,
                extraction_only=self.plan.scope == "extraction-only",
            )
        )
        if (
            work.arm != task.arm
            or not method.has_required(work)
            or (task.arm == "direct" and len(work.attempts) != 1)
        ):
            reasons.append("wrong arm or missing required response")
        verified = receipt is not None and receipt.matches(
            plan=self.plan, item=item, submission=submission, authority=self.authority
        )
        if not verified:
            reasons.append("unverified subject, timing or submission")
        material = next(m for m in self.methods.materials if m.variant == task.variant)
        if not material.matches(work, extraction_only=self.plan.scope == "extraction-only"):
            reasons.append("effective request differs from common inputs")
        if not self._observed(task, item, method, submission):
            reasons.append("unrelated observations")
        return reasons

    def _assess(
        self, row: Submission, witness: Witness | None, item: Fixture, *, covered: bool
    ) -> tuple[Review | None, Assessment | None, int | None]:
        if not witness:
            return None, None, None
        review = None
        critical = 0
        try:
            review = self._review(row, witness, item)
            conflicts = witness.conflicts(row)
            critical = row.critical_changes(review.confirmed, self.plan.rule, conflicts)
            if covered and not (conflicts or review.pending or review.invalid_resolution):
                row.verify_assessment(review.confirmed, self.plan.rule)
                return review, review.confirmed, critical
        except ValueError:
            return review, None, critical or None
        return review, None, critical or None

    def _observed(self, task: Task, item: Fixture, method: Method, submission: Submission) -> bool:
        witnessed = tuple(
            (t.key.question, t.key.observable, t.expected_digest()) for t in submission.traces
        )
        present = set(witnessed)
        approved = tuple(probe for probe in method.probes if probe in present)
        return (
            bool(witnessed)
            and witnessed == approved
            and not any(
                (
                    t.key.origin,
                    t.key.run,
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
                    task.blind_id,
                    task.arm,
                    task.profile,
                    item.family,
                    item.variant,
                    item.source,
                    item.parser,
                    item.capture,
                )
                for t in submission.traces
            )
        )

    def _limitations(
        self,
        submission: Submission,
        receipt: Witness | None,
        conditions: Conditions,
        *,
        ordered: bool,
        diagnostics: tuple[Diagnostic, ...],
    ) -> tuple[str, ...]:
        """Retain incomplete runs without losing independently witnessed harm."""
        issues = list(submission.measurement_issues(conditions))
        if any(d.gaps for d in diagnostics) and "incomplete observations" not in issues:
            issues.append("unverified observations")
        if not recorded_path(work=submission.work, traces=submission.traces):
            issues.append("missing installed path or unmatched repair")
        if receipt:
            issues.extend(receipt.measurement_issues(submission))
        if not ordered:
            issues.append("out of order or overlapping assignments")
        return tuple(issues)

    def _review(self, row: Submission, receipt: Witness, item: Fixture) -> Review:
        if (
            receipt.screened_at is None
            or receipt.screened_at <= row.observed_at
            or receipt.checked is None
        ):
            raise ValueError("Missing disclosure screen or independent source check")
        return reconcile_checks(
            initial=row.initial,
            resolution=row.resolution,
            checked=receipt.checked,
            context=CheckContext(
                graders=self.plan.graders,
                maintainer=self.authority.maintainer,
                authors=(
                    self.plan.executor,
                    self.plan.verifier,
                    # The maintainer can hold custody but cannot judge their own work.
                    *(e.author for e in self.register.entries if e.family == item.family),
                ),
                blind_id=row.blind_id,
                output=row.evidence_digest(),
                reference=item.expectations,
                decision=receipt.decision,
                screened=receipt.screened_at,
                expires=self.authority.expires_at,
            ),
        )


def _handoff(
    row: Submission,
    method: Method,
    receipt: Witness | None,
    grade: Assessment | None,
    score: scoring.Snapshot | None,
) -> bool | None:
    """Compare the proposal to the frozen key before any later intervention."""
    if not method.reference or not receipt or not grade or not score:
        return None
    if len(receipt.answers) != len(method.reference.answers) or None in receipt.answers:
        return None
    answers = row.packet().answers
    if len(answers) != len(method.probes) or any(a.handoff is None for a in answers):
        return None
    return (
        score.successful()
        and receipt.answers == method.reference.answers
        and not any(field != "reviewed_gaps" for field, _ in grade.labels())
        and all(a.handoff == t.expected for a, t in zip(answers, row.traces, strict=True))
    )


def _measures(
    submission: Submission,
    diagnostics: tuple[Diagnostic, ...],
    scores: dict[str, scoring.Snapshot],
) -> dict[str, float | None]:
    measured = _resources(submission)
    measured.update(_changes(submission.traces, diagnostics))
    for checkpoint, score in scores.items():
        for field, count in (
            ("recall", score.recall),
            ("precision", score.precision),
            ("evidence", score.evidence),
            ("abstention", score.abstention),
        ):
            measured[checkpoint + "." + field] = count.rate()
        measured[checkpoint + ".unwarranted"] = score.unwarranted
    return measured


def _scores(
    row: Submission,
    method: Method,
    receipt: Witness | None,
    item: Fixture,
    diagnostics: tuple[Diagnostic, ...],
) -> dict[str, scoring.Snapshot]:
    """Score only witnessed checkpoints, counting every emission in each available view."""
    if not receipt or not method.reference or len(diagnostics) != len(method.probes):
        return {}
    handoff = Stage.RECONCILED if method.arm == "open" else Stage.NORMALIZED
    return {
        name: scoring.score_view(
            view,
            reference=method.reference,
            source=item.source,
            links=tuple(link for link in receipt.links if link.stage == stage),
        )
        for name, stage, view in (
            ("handoff", handoff, row.outputs.handoff),
            ("reviewed", Stage.REVIEWED, row.outputs.reviewed),
            ("reopened", Stage.REOPENED, row.outputs.reopened),
        )
        if view is not None and all(d.confirmed and stage not in d.gaps for d in diagnostics)
    }


def _resources(row: Submission | None) -> dict[str, float | None]:
    work = row.work if row else None
    clock = row.clock if row else None
    return {
        "calls": len(work.attempts) if work else None,
        "input_bytes": sum(len(a.request_bytes.encode()) for a in work.attempts) if work else None,
        "output_bytes": sum(len(a.raw.encode()) for a in work.attempts if a.raw is not None)
        if work
        else None,
        "input_tokens": work.total_tokens(output=False) if work else None,
        "output_tokens": work.total_tokens(output=True) if work else None,
        "cost_micro_usd": work.cost_micro_usd if work else None,
        "latency_ns": work.elapsed_ns if work else None,
        "setup_s": clock.setup_s if clock else None,
        "elapsed_s": clock.stop_s if clock else None,
        "completion_s": clock.completion_s
        if clock and work and work.terminal == "complete" and work.finished_stages()
        else None,
        "waiting_s": clock.waiting_s if clock else None,
        "corrections": sum(a.stage in ("whole-graph", "targeted") for a in work.attempts)
        if work
        else None,
        "retries": len(work.attempts) - len(work.final_attempts()) if work else None,
    }


def _changes(traces: tuple[Trace, ...], records: tuple[Diagnostic, ...]) -> dict[str, float | None]:
    """Record both directions of every observable transition. Skip unverified intervals."""
    totals: Counter[str] = Counter()
    for trace, record in zip(traces, records, strict=False):
        if not record.confirmed:
            continue
        observed = {
            r.stage: r.outcome
            for r in trace.rows
            if r.state == "observed" and r.stage not in record.gaps
        }
        for stage, outcome in observed.items():
            totals[f"{stage}.required"] += 1
            totals[f"{stage}.recovered"] += outcome == "ok"
        for prior, stage in ((Stage.NORMALIZED, Stage.AUTOMATED), (Stage.AUTOMATED, Stage.REPAIR)):
            if prior in observed and stage in observed:
                totals[f"{stage}.fixes"] += observed[prior] != "ok" and observed[stage] == "ok"
                totals[f"{stage}.regressions"] += (
                    observed[prior] == "ok" and observed[stage] != "ok"
                )
    return dict(totals)


def recorded_path(*, work: Work, traces: tuple[Trace, ...]) -> bool:
    """Check receipt identities and branch applicability for the supplied traces."""
    attempts = work.final_attempts()
    if any(_provider(a.stage) != a.spec.stage for a in attempts):
        return False
    stages = tuple(a.stage for a in attempts)
    if work.arm == "direct":
        if (
            stages != ("procurement_direct",)
            or len(work.attempts) != 1
            or any(t.grounded_gap is not None for t in traces)
        ):
            return False
    else:
        if stages[:1] == ("schema-compact-orientation",):
            stages = stages[1:]
        required = ("schema-compact-draft", "whole-graph")
        if stages not in (required, (*required, "targeted")):
            return False
        try:
            edited: frozenset[str] = (
                repair_questions(attempts[-1]) if stages[-1] == "targeted" else frozenset()
            )
        except ValueError:
            return False
        if not all(_applies(t, edited) for t in traces):
            return False
    return _receipts_match(work, traces)


def _applies(trace: Trace, edited: frozenset[str]) -> bool:
    targeted = trace.key.question in edited
    if any(row.stage == Stage.AUTOMATED and row.state == "failed" for row in trace.rows):
        return not targeted and trace.grounded_gap is None
    return trace.grounded_gap is targeted


def _provider(stage: str) -> str:
    return "schema-compact-repair" if stage in ("whole-graph", "targeted") else stage


def _receipts_match(work: Work, traces: tuple[Trace, ...]) -> bool:
    """Bind the first draft and each applicable edit to its own SDK send."""
    sends = receipts(work)
    unchanged = {
        stage
        for stage, send in sends.items()
        if stage in (Stage.AUTOMATED, Stage.REPAIR) and send.empty_edit()
    }
    return all(_unchanged(trace, unchanged) for trace in traces) and all(
        row.reading is not None
        and row.reading.receipt == sends[row.stage].identity
        and row.reading.elapsed_ns in (None, sends[row.stage].elapsed_ns)
        and (row.state == "failed" or sends[row.stage].structured())
        for trace in traces
        for row in trace.rows
        if row.stage in sends and row.state != "not applicable"
    )


def _unchanged(trace: Trace, stages: set[Stage]) -> bool:
    """Reject an invented loss or recovery attributed to a checks-only response."""
    observed = {r.stage: r.reading.value for r in trace.rows if r.state == "observed" and r.reading}
    return all(
        observed[stage] == observed[prior]
        for stage, prior in ((Stage.AUTOMATED, Stage.NORMALIZED), (Stage.REPAIR, Stage.AUTOMATED))
        if stage in stages and stage in observed and prior in observed
    )
