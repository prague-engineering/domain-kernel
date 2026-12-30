"""Reconcile a sealed assignment ledger offline. Never launch or select a method."""

import json
from collections import Counter
from collections.abc import Callable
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
from domain_kernel import evaluation as ev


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

    def evidence_digest(self) -> str:
        """Private commitment to the exact artifact issued for grading, before votes."""
        return fingerprint(self.model_dump_json(exclude={"initial", "resolution"}).encode())


@dataclass(frozen=True, slots=True)
class _Projection:
    """Check each observation against its own indexed output and independent marks."""

    targets: dict[Stage, dict[tuple[Kind, int], str]]
    links: tuple[Link, ...]
    method: Method

    def supports(self, trace: Trace, stage: Stage, values: tuple[str, ...]) -> bool | None:
        """Distinguish a contradiction from an incomplete independent inventory."""
        actual = self.targets.get(stage)
        if actual is None:
            return None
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
            if set(actual.values()).intersection((*trace.expected, *alternatives)):
                return False
            return True if accounted == actual.keys() else None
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

    def resolve(
        self,
        trace: Trace,
        answer: Answer,
        observed: Diagnostic,
        *,
        review: Review | None,
        rule: Rule,
    ) -> Diagnostic:
        """Resolve the checkpoint evidence and scoped judgment once for this fact."""
        handoff = Stage.RECONCILED if self.method.arm == "open" else Stage.NORMALIZED
        name = trace.key.observable
        late = (Stage.REVIEWED, Stage.REOPENED)
        pending: frozenset[tuple[str, str]] = review.pending if review else frozenset()
        gaps: set[Stage] = set()
        conflicts: list[Stage] = []
        for row in trace.rows:
            if row.stage not in (Stage.RAW, handoff, *late):
                continue
            if row.reading and row.state == "observed":
                supported = self.supports(trace, row.stage, row.reading.value)
            else:
                supported = False if row.state == "failed" and self.targets.get(row.stage) else None
            if supported is False:
                conflicts.append(row.stage)
            if not supported or (row.stage in late and ("reviewed_gaps", name) in pending):
                gaps.add(row.stage)
        omitted = bool(trace.expected) and answer.handoff == ()
        confirmed = (
            review is not None
            and ("omitted", name) not in pending
            and (omitted or ("unsupported", name) not in pending)
            and handoff not in conflicts
            and (name in review.confirmed.omitted) == omitted
            and (
                not answer.handoff
                or answer.handoff == trace.expected
                or name in review.confirmed.unsupported
            )
        )
        # A disputed handoff cannot certify the first loss. Independently checked
        # review and reopening survive that dispute on their own evidence.
        if not confirmed:
            gaps.update(
                r.stage
                for r in trace.rows
                if r.state == "observed" and (r.stage not in late or review is None)
            )
        if review and name not in review.confirmed.reviewed_gaps:
            gaps.update(
                stage
                for stage, value in (
                    (Stage.REVIEWED, answer.reviewed),
                    (Stage.REOPENED, answer.reopened),
                )
                if value is not None and value != trace.expected
            )
        return observed.reconcile(
            trace, frozenset(gaps), confirmed=confirmed, critical=name in rule.critical_omissions
        ).model_copy(
            update={
                "conflicts": tuple(conflicts),
                "omitted": omitted and confirmed,
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Decision:
    """Subject decisions and independent judgments for one assignment."""

    diagnostics: tuple[Diagnostic, ...] = ()
    grade: Assessment | None = None
    critical: int | None = None
    settled: Assessment | None = None
    handoff_pending: bool = True

    def proven_failure(self) -> bool:
        """An agreed omission or negative check survives unrelated uncertainty."""
        if self.settled is None:
            return False
        return (
            any(d.omitted for d in self.diagnostics)
            or bool(self.settled.failed_probes)
            or any(
                d.confirmed and d.observable in self.settled.unsupported for d in self.diagnostics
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

    def covers(self, submission: Submission, method: Method, review: Review | None) -> bool:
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
                unsupported=review.confirmed.unsupported if review else (),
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
            result.append(projection.resolve(trace, answer, diagnostic, review=review, rule=rule))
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
    verified_sends: bool = False
    successful: bool = False
    metrics: dict[str, float | None]
    checkpoints: dict[str, scoring.Snapshot]
    terminal: Terminal | None
    reason: Text
    limitations: tuple[Text, ...]
    diagnostics: tuple[Diagnostic, ...] = ()


class ProfileReport(Artifact):
    """Descriptive results only. Keep the two method denominators separate."""

    origin: Literal["synthetic", "live"]
    protocol: Digest
    framework: Text
    scoring_version: Text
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
                eligible = (
                    a.verified_sends and b.verified_sends
                    if key in ("calls", "input_bytes", "output_bytes", "corrections", "retries")
                    else a.matched and b.matched
                )
                values[key] = y - x if x is not None and y is not None and eligible else None
            result.append(scoring.Pair(family=a.delivery.family, trial=trial, difference=values))
        return tuple(result)

    def ranking(self) -> tuple[tuple[str, int], ...]:
        """Order by worst witnessed severity, distinct families, then stage name."""
        groups: dict[str, set[str]] = {}
        severity: dict[str, int] = {}
        for finding in self.findings:
            for d in finding.diagnostics:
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
        cls,
        *,
        profile: str,
        plan: Protocol,
        rows: tuple[tuple[Task, Finding], ...],
        framework: str,
        scoring_version: str,
    ) -> Self:
        """Only all successful repeats earn a successful family result."""

        def summarize(arm: Arm) -> Summary:
            selected = tuple(finding.delivery for task, finding in rows if task.arm == arm)
            return Summary.measure(results=selected)

        compact, direct = summarize("open"), summarize("direct")
        issues: list[str] = []
        if compact.vetoed or direct.vetoed:
            issues.append("critical veto")
        if compact.missing or direct.missing:
            issues.append("incomplete pairs")
        return cls(
            origin=plan.mode,
            protocol=plan.digest(),
            framework=framework,
            scoring_version=scoring_version,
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

    def replay(
        self, *, payload: bytes, expected_digest: str, export: Callable[[str], None] | None = None
    ) -> tuple[ProfileReport, ...]:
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
            ledger.submissions,
            witnesses=ledger.witnesses,
            reproducing=ledger.reproduction,
            export=export,
        )

    def reconcile(
        self,
        submissions: tuple[Submission, ...],
        *,
        witnesses: tuple[Witness, ...] = (),
        reproducing: bool = False,
        export: Callable[[str], None] | None = None,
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
        self._verify_attempts(submissions, witnesses)
        # Sealed ledgers and common rows remain independently readable without the framework.
        from benchmarks import evaluation  # noqa: PLC0415 -- Ledger reads need only the SDK.

        conflicts = self._out_of_order(verified, tasks)
        roster = {task.blind_id: (i, task) for i, task in enumerate(tasks, 1)}
        findings: dict[str, Finding] = {}

        def inspect_saved(identity: str) -> evaluation.Evidence:
            index, task = roster[identity]
            finding = self._finding(
                task,
                index,
                by_id.get(identity),
                verified.get(identity),
                ordered=identity not in conflicts,
            )
            findings[identity] = finding
            return evaluation.Evidence(
                identity=finding.task.blind_id,
                delivery=finding.terminal or "absent",
                assessed=finding.delivery.grade is not None,
                measures=tuple((k, v) for k, v in finding.metrics.items() if v is not None),
            )

        report = evaluation.evaluate(assigned=tuple(roster), read=inspect_saved)
        if export:
            export(report.analyses[0].model_dump_json())
        return tuple(
            ProfileReport.from_rows(
                profile=profile.name,
                plan=self.plan,
                framework=evaluation.FRAMEWORK,
                scoring_version=evaluation.SCORING,
                rows=tuple(
                    (task, findings[task.blind_id])
                    for task in tasks
                    if task.profile == profile.name
                ),
            )
            for profile in self.plan.profiles
        )

    def _verify_attempts(
        self, submissions: tuple[Submission, ...], witnesses: tuple[Witness, ...]
    ) -> None:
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
        method = next(
            m for m in self.methods.items if (m.variant, m.arm) == (task.variant, task.arm)
        )
        if submission is None:
            metrics = _resources(None)
            metrics.update({"missing": 1, "success": None})
            if method.reference:
                rubric = scoring.Rubric.bind(method.reference, source=item.source)
                metrics["assigned.recall"] = rubric.missing(task.blind_id)
            return Finding(
                task=task,
                category=item.categories[0],
                metrics=metrics,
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
        present = {(t.key.question, t.key.observable) for t in submission.traces}
        expected = {(q, name) for q, name, _ in method.probes}
        if missing := expected - present:
            reasons.append("incomplete observable roster")
            reasons.extend(f"absent trace {q}/{name}" for q, name in sorted(missing))
        decision = self._assess(
            submission, receipt if attributable else None, item, method, reasons
        )
        grade, critical, diagnostics = decision.grade, decision.critical, decision.diagnostics
        reasons.extend(
            self._limitations(
                submission, receipt, conditions, ordered=ordered, diagnostics=diagnostics
            )
        )
        scope = frozenset(
            stage
            for stage in Stage
            if {(d.question, d.observable) for d in diagnostics if stage in d.verified} == expected
        )
        scores = _scores(submission, method, receipt, item, scope)
        for name, score in scores.items():
            reasons.extend(
                f"{name}/{subject} lacks a unique SDK mapping" for subject in score.unresolved
            )
        measured = _measures(submission, scope, scores)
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
        )
        handoff = (
            _handoff(submission, method, receipt, decision.settled, scores.get("handoff"))
            if matched
            else None
        )
        if handoff is True and decision.handoff_pending:
            handoff = None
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
            semantic_success=False
            if decision.proven_failure()
            else _success(grade, scores, handoff=handoff, keyed=method.reference is not None),
            clock=submission.clock,
            complete=not reasons,
            failed=work.terminal in {"failed", "incomplete", "ineligible"}
            or (bool(work.attempts) and not work.finished_stages())
            or (submission.clock is not None and submission.clock.end != "complete"),
            verified_execution=attributable,
            cost_micro_usd=work.cost_micro_usd,
        )
        measured["success"] = int(delivery.outcome) if delivery.outcome is not None else None
        measured["missing"] = int(delivery.missing)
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
            verified_sends=attributable
            and ordered
            and receipt is not None
            and receipt.effective_limits == profile.limits
            and work.transport_identities is not None
            and work.transport_endpoints is not None,
            successful=delivery.outcome is True,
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
        self,
        row: Submission,
        witness: Witness | None,
        item: Fixture,
        method: Method,
        reasons: list[str],
    ) -> Decision:
        if not witness:
            return Decision()
        review = self._review(row, witness, item)
        covered = witness.covers(row, method, review)
        if not covered:
            reasons.append("unverified or uncovered model output")
        diagnostics = witness.diagnostics(row, review, self.plan.rule, method)
        if review is None:
            reasons.append("unresolved judgment")
            return Decision(diagnostics=diagnostics)
        reasons.extend(f"pending {field}/{name}" for field, name in sorted(review.pending))
        reasons.extend(
            f"conflicting {d.question}/{d.observable}/{stage}"
            for d in diagnostics
            for stage in d.conflicts
        )
        checked = review.confirmed
        rule = self.plan.rule
        critical = (
            sum(d.omitted and d.observable in rule.critical_omissions for d in diagnostics)
            + len(set(checked.critical).intersection(rule.critical_errors))
            + int(checked.integrity_regression)
            + int(checked.unsupported_consequential)
        )
        valid = not review.pending and not review.invalid_resolution
        complete = covered and valid and _consistent(row, checked, rule, diagnostics)
        if not complete:
            reasons.append("unresolved judgment")
        return Decision(
            diagnostics=diagnostics,
            grade=checked if complete else None,
            settled=checked,
            handoff_pending=review.invalid_resolution
            or any(category != "reviewed_gaps" for category, _ in review.pending),
            critical=critical if complete else critical or None,
        )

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

    def _review(self, row: Submission, receipt: Witness, item: Fixture) -> Review | None:
        try:
            return self._checked_review(row, receipt, item)
        except ValueError:
            return None

    def _checked_review(self, row: Submission, receipt: Witness, item: Fixture) -> Review:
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


def _consistent(
    row: Submission, checked: Assessment, rule: Rule, diagnostics: tuple[Diagnostic, ...]
) -> bool:
    """A complete grade covers the whole measured inventory without contradictions."""
    gaps = {
        a.observable
        for a, t in zip(row.packet().answers, row.traces, strict=True)
        if (a.reviewed is not None and a.reviewed != t.expected)
        or (a.reopened is not None and a.reopened != t.expected)
    }
    names = {d.observable for d in diagnostics}
    return (
        all(d.confirmed and not d.conflicts for d in diagnostics)
        and set(checked.omitted) == {d.observable for d in diagnostics if d.omitted}
        and set(checked.critical) <= set(rule.critical_errors)
        and gaps <= set(checked.reviewed_gaps) <= names
        and set(checked.unsupported) <= names
    )


def _handoff(
    row: Submission,
    method: Method,
    receipt: Witness | None,
    grade: Assessment | None,
    score: scoring.Snapshot | None,
) -> bool | None:
    """Compare the proposal to the frozen key before any later intervention."""
    if not method.reference or not receipt or not grade or not score or score.unresolved:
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


def _success(
    grade: Assessment | None,
    scores: dict[str, scoring.Snapshot],
    *,
    handoff: bool | None,
    keyed: bool,
) -> bool | None:
    if grade is not None and grade.labels():
        return False
    if handoff is False or any(not s.successful() and not s.unresolved for s in scores.values()):
        return False
    if (
        grade is None
        or any(s.unresolved for s in scores.values())
        or (keyed and (handoff is None or set(scores) != {"handoff", "reviewed", "reopened"}))
    ):
        return None
    return True


def _measures(
    submission: Submission,
    scope: frozenset[Stage],
    scores: dict[str, scoring.Snapshot],
) -> dict[str, float | None]:
    measured = _resources(submission)
    measured.update(_changes(submission.traces, scope))
    for checkpoint, score in scores.items():
        for field, count in (
            ("recall", score.recall),
            ("precision", score.precision),
            ("evidence", score.evidence),
            ("resolution", score.resolution),
            ("sufficient", score.sufficient),
            ("abstention", score.abstention),
        ):
            measured[checkpoint + "." + field] = (
                None
                if score.unresolved and field not in ("abstention", "resolution")
                else count.rate()
            )
        measured[checkpoint + ".unwarranted"] = score.unwarranted
    measured["assigned.recall"] = measured.get("handoff.recall")
    return measured


def _scores(
    row: Submission,
    method: Method,
    receipt: Witness | None,
    item: Fixture,
    scope: frozenset[Stage],
) -> dict[str, scoring.Snapshot]:
    """Score only witnessed checkpoints, counting every emission in each available view."""
    if not receipt or not method.reference:
        return {}
    handoff = Stage.RECONCILED if method.arm == "open" else Stage.NORMALIZED
    rubric = scoring.Rubric.bind(method.reference, source=item.source)
    return {
        name: scoring.checkpoint(
            view,
            identity=row.blind_id,
            stage=sdk_stage,
            rubric=rubric,
            links=tuple(link for link in receipt.links if link.stage == stage),
        )
        for name, stage, sdk_stage, view in (
            ("handoff", handoff, ev.Stage.PENDING, row.outputs.handoff),
            ("reviewed", Stage.REVIEWED, ev.Stage.REVIEWED, row.outputs.reviewed),
            ("reopened", Stage.REOPENED, ev.Stage.REOPENED, row.outputs.reopened),
        )
        if view is not None and stage in scope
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


def _changes(traces: tuple[Trace, ...], scope: frozenset[Stage]) -> dict[str, float | None]:
    """Full measures require the complete frozen scope at each endpoint."""
    actual = {
        stage: tuple(r.outcome == "ok" for t in traces for r in t.rows if r.stage == stage)
        for stage in scope
    }
    values: dict[str, float | None] = {}
    for stage in Stage:
        outcomes = actual.get(stage)
        values[f"{stage}.required"] = len(outcomes) if outcomes is not None else None
        values[f"{stage}.recovered"] = sum(outcomes) if outcomes is not None else None
    for prior, stage in ((Stage.NORMALIZED, Stage.AUTOMATED), (Stage.AUTOMATED, Stage.REPAIR)):
        if prior in actual and stage in actual:
            changes = Counter(zip(actual[prior], actual[stage], strict=True))
            values[f"{stage}.fixes"] = changes[False, True]
            values[f"{stage}.regressions"] = changes[True, False]
        else:
            values[f"{stage}.fixes"] = values[f"{stage}.regressions"] = None
    return values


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
