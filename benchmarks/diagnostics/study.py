"""Reconcile a sealed assignment ledger offline. Never launch or select a method."""

import json
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import NonNegativeInt, PositiveInt

from benchmarks.diagnostics.grading import (
    Assessment,
    Clock,
    Delivery,
    Panel,
    Summary,
    Vote,
    active_seconds,
    paired_interval,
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
from benchmarks.diagnostics.reconstruction import Reconstruction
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
    rank,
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

    def expectation_pin(self) -> str:
        """Both arms must agree with the independently frozen observable key."""
        return fingerprint(json.dumps((self.probes, self.kinds), separators=(",", ":")).encode())

    def has_required(self, work: Work) -> bool:
        """Check pass identity and order. A failed edit can leave a real handoff."""
        stages = tuple(send.stage for send in work.final_attempts())
        return tuple(stage for stage in stages if stage in self.required) == self.required


class Methods(Artifact):
    """Signed stage and input roster, shared across profiles."""

    items: tuple[Method, ...]
    materials: tuple[Material, ...]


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
        if self.changed_by_reviewer() and not (self.clock and self.clock.correction_seconds):
            reasons.append("missing correction time")
        if self.clock is None or self.clock.completion_s is None:
            reasons.append("unfinished clock")
        return tuple(reasons)

    def changed_by_reviewer(self) -> bool:
        """A witnessed change from automated handoff to confirmed review requires edit time."""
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

    def agreed_harm(
        self, agreed: Assessment, rule: Rule, conflicts: frozenset[tuple[str, Stage]]
    ) -> bool:
        """Count only independently confirmed and applicable shared labels."""
        answers = self._answers()
        handoff = Stage.RECONCILED if self.work.arm == "open" else Stage.NORMALIZED
        omitted = self._omissions(answers) - {name for name, stage in conflicts if stage == handoff}
        names = {a.observable for a in answers} - {
            name for name, stage in conflicts if stage != handoff
        }
        return agreed.model_copy(
            update={
                "omitted": tuple(x for x in agreed.omitted if x in omitted),
                "reviewed_gaps": tuple(x for x in agreed.reviewed_gaps if x in names),
                "critical": tuple(x for x in agreed.critical if x in rule.critical_errors),
            }
        ).veto(rule)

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


class Witness(Artifact):
    """Independent host copy of start, qualification, observations and sealed judgments."""

    blind_id: BlindId
    plan: Digest
    subject: Digest
    build: Digest
    inputs: Digest
    negative_probes: Digest
    reconstruction: Reconstruction | None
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
        handoff = Stage.RECONCILED if submission.work.arm == "open" else Stage.NORMALIZED
        return frozenset(
            (t.key.observable, row.stage)
            for t in submission.traces
            for row in t.rows
            if row.stage in (handoff, Stage.REVIEWED, Stage.REOPENED)
            and row.state == "observed"
            and row.reading
            and not row.reading.value
            and (t.key.question, t.key.observable, row.stage) in marked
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
            )
        )

    def diagnostics(self, submission: Submission) -> tuple[Diagnostic, ...]:
        """Only for exchanges already attributed to this independently verified subject."""
        sends = receipts(submission.work)
        return tuple(
            inspect_trace(
                t,
                sends=sends,
                edits=self.edits,
                duration_ns=(self.stopped_at - self.started_at) * 1_000_000_000,
            )
            for t in submission.traces
        )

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
        if (
            self.handoff_ns is None
            or not submission.work.elapsed_ns <= self.handoff_ns <= duration * 1_000_000_000
            or submission.clock is None
            or not submission.clock.after_handoff(self.handoff_ns)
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


class Finding(Artifact):
    """Retain the reason for every withheld comparison and the delivery denominator."""

    delivery: Delivery
    terminal: Terminal | None
    reason: Text
    limitations: tuple[Text, ...]
    diagnostics: tuple[Diagnostic, ...] = ()


class Criteria(Artifact):
    """Report each signed criterion for direct minus compact. Never select a method."""

    extra_cost_micro_usd: float
    extra_active_s: float
    extra_elapsed_s: float
    resources_within_rule: bool
    meaningful: bool | None
    noninferior: bool | None
    equivalent: bool | None

    @classmethod
    def compare(
        cls,
        *,
        rows: tuple[tuple[Task, Finding], ...],
        rule: Rule,
        interval: tuple[float, float] | None,
    ) -> Self:
        """Compare assignment means and both endpoints to the precommitted rule."""
        cost = active = elapsed = 0
        for task, finding in rows:
            row = finding.delivery
            if row.cost_micro_usd is None or row.clock is None:
                raise ValueError("Incomplete paired measurement")
            sign = 1 if task.arm == "direct" else -1
            cost += sign * row.cost_micro_usd
            active += sign * active_seconds(row.clock.intervals)
            elapsed += sign * row.clock.stop_s
        pairs = len(rows) // 2
        within = (
            cost <= pairs * rule.cost_delta_micro_usd
            and active <= pairs * rule.active_increase_s
            and elapsed <= pairs * rule.elapsed_increase_s
        )
        return cls(
            extra_cost_micro_usd=cost / pairs,
            extra_active_s=active / pairs,
            extra_elapsed_s=elapsed / pairs,
            resources_within_rule=within,
            meaningful=None if interval is None else interval[0] >= rule.improvement,
            noninferior=None if interval is None else interval[0] >= -rule.noninferiority,
            equivalent=None
            if interval is None
            else -rule.noninferiority <= interval[0] <= interval[1] <= rule.noninferiority,
        )


class ProfileReport(Artifact):
    """One named profile only. No selection, threshold tuning or cross-profile pooling."""

    origin: Literal["synthetic", "live"]
    protocol: Digest
    profile: Text
    compact: Summary
    direct: Summary
    findings: tuple[Finding, ...]
    interval: tuple[float, float] | None
    criteria: Criteria | None
    limitations: tuple[Text, ...]

    def ranking(self) -> tuple[tuple[str, int], ...]:
        """Rank only independently reconciled defects in this profile."""
        return rank(
            {
                (finding.delivery.family, loss.by)
                for finding in self.findings
                for observation in finding.diagnostics
                for loss in observation.losses
                if loss.exact
            }
        )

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
        criteria = None
        if (
            not compact.missing
            and not direct.missing
            and not any(finding.limitations for _, finding in rows)
        ):
            interval = paired_interval(
                differences=tuple(
                    int(family in direct.usable) - int(family in compact.usable)
                    for family in families
                ),
                rule=plan.rule,
            )
            criteria = Criteria.compare(rows=rows, rule=plan.rule, interval=interval)
        limitations: list[str] = []
        if compact.vetoed or direct.vetoed:
            limitations.append("critical veto")
        if criteria is None:
            limitations.append("incomplete pairs")
        else:
            if not criteria.resources_within_rule:
                limitations.append("resource or cost increase outside signed allowance")
            if interval is None:
                limitations.append("insufficient precision")
        return cls(
            limitations=tuple(limitations),
            criteria=criteria,
            origin=plan.mode,
            protocol=plan.digest(),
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
        originals = {item.variant: item for item in self.register.entries}
        sources = {item.variant: item for item in self.methods.materials}
        if (
            originals.keys() != sources.keys()
            or len(sources) != len(self.methods.materials)
            or any(
                sources[key].digest() != item.inputs
                or sources[key].question_pin() != item.questions
                for key, item in originals.items()
            )
        ):
            raise ValueError("Missing or altered common inputs")
        pins = {
            entry.variant: (entry.expectations, entry.negative_probes)
            for entry in self.register.entries
        }
        required = {(task.variant, task.arm) for task in self.plan.tasks}
        actual = {(item.variant, item.arm) for item in self.methods.items}
        if (
            self.methods.digest() != self.plan.methods
            or required != actual
            or len(actual) != len(self.methods.items)
            or any(
                not item.probes
                or len(item.kinds) != len(item.probes)
                or len({(q, o) for q, o, _ in item.probes}) != len(item.probes)
                or (item.expectation_pin(), item.negative_probes) != pins.get(item.variant)
                or len(set(item.stages)) != len(item.stages)
                or len(set(item.required)) != len(item.required)
                or not item.required
                or not {_provider(stage) for stage in item.required}
                <= {stage.stage for stage in item.stages}
                or {q for q, _, _ in item.probes} != {q.id for q in sources[item.variant].questions}
                for item in self.methods.items
            )
        ):
            raise ValueError("Missing or altered methods")

    def reconcile(
        self,
        submissions: tuple[Submission, ...],
        *,
        witnesses: tuple[Witness, ...] = (),
        reproducing: bool = False,
    ) -> tuple[ProfileReport, ...]:
        """Join from the signed roster so an unreturned assignment cannot disappear."""
        self.preflight(at=self.authority.assignment_time, reproducing=reproducing)
        by_id = {row.blind_id: row for row in submissions}
        verified = {receipt.blind_id: receipt for receipt in witnesses}
        if len(verified) != len(witnesses) or not verified.keys() <= {
            task.blind_id for task in self.plan.tasks
        }:
            raise ValueError("Unexpected or duplicate receipt")
        if len(by_id) != len(submissions) or not set(by_id) <= {
            task.blind_id for task in self.plan.tasks
        }:
            raise ValueError("Unexpected or duplicate submission")
        conflicts = self._out_of_order(verified)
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
                    for index, task in enumerate(self.plan.tasks, 1)
                    if task.profile == profile.name
                ),
            )
            for profile in self.plan.profiles
        )

    def _out_of_order(self, verified: dict[str, Witness]) -> set[str]:
        """One serial assignment at a time in the signed order, within and across profiles."""
        sequence = [
            verified[task.blind_id] for task in self.plan.tasks if task.blind_id in verified
        ]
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
        # A missing stage reading cannot undo a separately witnessed handoff.
        # The independent rebuild already checked the actual sequence of exchanges.
        attributable = not reasons
        if len(submission.traces) != len(method.probes):
            reasons.append("incomplete observable roster")
        covered = attributable and receipt is not None and receipt.covers(submission, method)
        if not covered:
            reasons.append("unverified or uncovered model output")
        diagnostics = receipt.diagnostics(submission) if covered and receipt else ()
        reasons.extend(
            self._limitations(
                submission, receipt, conditions, ordered=ordered, diagnostics=diagnostics
            )
        )
        grade = None
        confirmed_harm = False
        if attributable and receipt:
            try:
                panel = self._panel(task, item, submission, receipt)
                agreed = panel.consensus(initial=submission.initial, after=submission.observed_at)
                conflicts = receipt.conflicts(submission)
                confirmed_harm = submission.agreed_harm(agreed, self.plan.rule, conflicts)
                grade = self._grade(panel, submission, covered=covered, conflicts=conflicts)
            except ValueError:
                reasons.append("unresolved judgment")
        return Finding(
            delivery=Delivery(
                blind_id=task.blind_id,
                family=item.family,
                grade=grade,
                confirmed_harm=confirmed_harm,
                clock=submission.clock,
                complete=not reasons,
                failed=work.terminal in {"failed", "incomplete", "ineligible"}
                or (bool(work.attempts) and not work.finished_stages())
                or (
                    submission.clock is not None
                    and submission.clock.end in {"abandoned", "timeout", "failed"}
                ),
                cost_micro_usd=work.cost_micro_usd,
            ),
            terminal=work.terminal,
            reason=work.reason,
            diagnostics=diagnostics,
            limitations=tuple(reasons),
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

    def _panel(self, task: Task, item: Fixture, submission: Submission, receipt: Witness) -> Panel:
        if (
            receipt.screened_at is None
            or receipt.screened_at <= submission.observed_at
            or any(v.sealed_at <= receipt.screened_at for v in submission.initial)
        ):
            raise ValueError("Missing or late blinding screen")
        for vote in submission.initial:
            vote.check_seal(self.authority.expires_at)
        return Panel(
            blind_id=task.blind_id,
            output_digest=submission.evidence_digest(),
            authors=(task.reviewer, *self.register.exposed(item.family)),
            qualified=self.plan.graders,
            consequential=True,
            ambiguous=False,
        )

    def _grade(
        self,
        panel: Panel,
        submission: Submission,
        *,
        covered: bool,
        conflicts: frozenset[tuple[str, Stage]],
    ) -> Assessment | None:
        if conflicts:
            raise ValueError("Conflicting observation and witness")
        if submission.resolution:
            submission.resolution.check_seal(self.authority.expires_at)
        grade = panel.resolve(
            initial=submission.initial,
            resolution=submission.resolution,
            after=submission.observed_at,
        )
        submission.verify_assessment(grade, self.plan.rule)
        return grade if covered or grade.veto(self.plan.rule) else None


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
