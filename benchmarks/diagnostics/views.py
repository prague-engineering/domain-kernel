"""Neutral, complete models for independent grading of both proposal formats."""

import json
from collections import Counter
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, PositiveInt, ValidationInfo, model_validator

from benchmarks.diagnostics.trace import Artifact, Digest, Stage, Text
from benchmarks.procurement_score import Blind, Proposal

type Kind = Literal["concept", "relationship", "rule", "clarification"]


def _strict_blind(value: object, info: ValidationInfo) -> Blind:
    """The harness permits coercion. An imported diagnostic artifact must not."""
    if info.mode == "json":
        return Blind.model_validate_json(json.dumps(value), strict=True)
    return Blind.model_validate(value, strict=True)


def _strict_proposal(value: object, info: ValidationInfo) -> Proposal:
    if info.mode == "json":
        return Proposal.model_validate_json(json.dumps(value), strict=True)
    return Proposal.model_validate(value, strict=True)


type RecordedBlind = Annotated[Blind, BeforeValidator(_strict_blind)]
type RecordedProposal = Annotated[Proposal, BeforeValidator(_strict_proposal)]


class Link(Artifact):
    """One fact at one checkpoint and the exact output item to which it refers."""

    question: Text
    observable: Text
    stage: Stage
    value: Text
    quote: Text
    kind: Kind
    position: PositiveInt
    equivalence_basis: Digest | None = None


def _neutral(item: Proposal, names: dict[str, str]) -> Proposal:
    """Replace incidental identifiers together, retaining direction and rule structure."""

    def local(value: str | None) -> str | None:
        return None if value is None else names.get(value, "unresolved")

    rule = item.rule
    if rule:
        rule = rule.model_copy(
            update={
                "focus": local(rule.focus),
                "relationship": local(rule.relationship),
                "applicable_class": local(rule.applicable_class),
            }
        )
    return item.model_copy(
        update={
            "source": local(item.source),
            "target": local(item.target),
            "rule": rule,
        }
    )


def _grounded(item: Proposal, kinds: dict[str, str]) -> bool:
    if (
        not item.title.strip()
        or not item.meaning.strip()
        or not item.evidence
        or any(
            not all(value.strip() for value in (a.source, a.revision, a.locator, a.quote))
            for a in item.evidence
        )
    ):
        return False
    if item.kind == "relationship":
        return (
            kinds.get(item.source or "") == kinds.get(item.target or "") == "concept"
            and item.rule is None
        )
    if item.source is not None or item.target is not None:
        return False
    if item.kind == "concept":
        return item.rule is None
    rule = item.rule
    return bool(
        rule
        and kinds.get(rule.focus) == "concept"
        and kinds.get(rule.relationship) == "relationship"
        and (rule.applicable_class is None or kinds.get(rule.applicable_class) == "concept")
    )


def _ordered(items: tuple[Proposal, ...]) -> tuple[Proposal, ...]:
    """Resolve references in dependency order before comparing otherwise identical items."""
    originals = {p.id for p in items}
    if len(originals) != len(items) or any(not name.strip() for name in originals):
        raise ValueError("Missing or repeated proposal identity")
    referenced = {ref for p in items for ref in (p.source, p.target)}
    for item in items:
        if item.rule:
            referenced.update((item.rule.focus, item.rule.relationship, item.rule.applicable_class))
    names: dict[str, str] = {}
    result: list[Proposal] = []
    for kind in ("concept", "relationship", "rule"):
        group = [_neutral(p, names) for p in items if p.kind == kind]
        keys = {p.id: p.model_dump_json(exclude={"id"}) for p in group}
        copies = Counter(keys.values())
        for p in sorted(group, key=lambda p: keys[p.id]):
            if copies[keys[p.id]] > 1 and p.id in referenced:
                raise ValueError("Indistinguishable reference targets")
            names[p.id] = f"p{len(result) + 1}"
            result.append(p.model_copy(update={"id": names[p.id]}))
    return tuple(result)


class View(Artifact):
    """Full proposal content, including all anchors, unresolved matters and extra claims."""

    proposals: tuple[RecordedProposal, ...]
    clarifications: tuple[Text, ...]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Accept only local identifiers with no runner-assigned method identities."""
        if any(item.id != f"p{i}" for i, item in enumerate(self.proposals, 1)):
            raise ValueError("Non-neutral proposal identifier")
        return self

    @classmethod
    def from_blind(cls, original: Blind) -> Self:
        """Keep every output. Reference pack mappings are outside this comparison."""
        if original.mappings:
            raise ValueError("Cannot omit mappings from blind comparison")
        return cls(
            proposals=_ordered(original.proposals),
            clarifications=original.clarifications,
        )

    def for_grading(self) -> Self:
        """Show stable source references without revealing method-specific quote formats."""
        return self.model_copy(
            update={
                "proposals": tuple(
                    p.model_copy(
                        update={
                            "evidence": tuple(
                                anchor.model_copy(
                                    update={
                                        "quote": "[see cited source]"
                                        if anchor.quote.strip()
                                        else ""
                                    }
                                )
                                for anchor in p.evidence
                            )
                        }
                    )
                    for p in self.proposals
                )
            }
        )

    def same_model(self, other: Self | None) -> bool:
        """Compare every typed field. Python equality conflates booleans and integers."""
        return other is not None and self.model_dump_json() == other.model_dump_json()

    def grounded(self) -> bool:
        """Screen empty support and broken references. People check entailment."""
        return len(self.grounded_positions()) == len(self.proposals)

    def grounded_positions(self) -> frozenset[int]:
        """Keep independently grounded proposals visible even beside an unsupported extra."""
        kinds = {item.id: item.kind for item in self.proposals}
        return frozenset(i for i, item in enumerate(self.proposals, 1) if _grounded(item, kinds))

    def targets(self) -> dict[tuple[Kind, int], str]:
        """Distinguish a proposal from a clarification even when their text is identical."""
        result: dict[tuple[Kind, int], str] = {
            (p.kind, i): p.meaning for i, p in enumerate(self.proposals, 1)
        }
        for i, text in enumerate(self.clarifications, 1):
            result[("clarification", i)] = text
        return result


class Outputs(Artifact):
    """Complete neutral records. A missing model is different from an empty model."""

    handoff: View | None
    reviewed: View | None
    reopened: View | None

    def for_grading(self) -> Self:
        """Keep all private anchors intact in the submission and its pre-vote digest."""
        return self.model_copy(
            update={
                "handoff": self.handoff.for_grading() if self.handoff else None,
                "reviewed": self.reviewed.for_grading() if self.reviewed else None,
                "reopened": self.reopened.for_grading() if self.reopened else None,
            }
        )

    def coverage(
        self,
        *,
        handoff: Stage,
        links: tuple[Link, ...],
        kinds: dict[tuple[str, str], Kind],
        proposal_only: bool = False,
        unsupported: tuple[str, ...] = (),
    ) -> bool:
        """Require complete review of every proposal, rule and clarification for credit."""
        if any(kinds.get((link.question, link.observable)) != link.kind for link in links):
            return False
        for stage, view in (
            (handoff, self.handoff),
            (Stage.REVIEWED, self.reviewed),
            (Stage.REOPENED, self.reopened),
        ):
            if proposal_only and stage != handoff and view is None:
                continue
            if view is None:
                return False
            selected = [link for link in links if link.stage == stage]
            # A present, uncited claim is assessed only with an independent negative judgment.
            graded = view.grounded_positions() | {
                m.position
                for m in selected
                if m.observable in unsupported and m.kind != "clarification"
            }
            if (
                len(graded) != len(view.proposals)
                or {(link.kind, link.position) for link in selected} != view.targets().keys()
            ):
                return False
        if proposal_only and self.reviewed is None and self.reopened is None:
            return True
        return self.reviewed is not None and self.reviewed.same_model(self.reopened)
