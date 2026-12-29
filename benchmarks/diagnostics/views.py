"""Neutral, complete models for independent grading of both proposal formats."""

from typing import Literal, Self

from pydantic import PositiveInt, model_validator

from benchmarks.diagnostics.trace import Artifact, Stage, Text
from benchmarks.procurement_score import Blind, Proposal

type Kind = Literal["concept", "relationship", "rule", "clarification"]


class Link(Artifact):
    """One fact at one checkpoint and the exact output item to which it refers."""

    question: Text
    observable: Text
    stage: Stage
    value: Text
    quote: Text
    kind: Kind
    position: PositiveInt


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
            "id": names[item.id],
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


class View(Artifact):
    """Full proposal content, including all anchors, unresolved matters and extra claims."""

    proposals: tuple[Proposal, ...]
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
        items = sorted(
            original.proposals,
            key=lambda p: p.model_dump_json(exclude={"id", "source", "target", "rule"}),
        )
        names = {p.id: f"p{i}" for i, p in enumerate(items, 1)}
        if len(names) != len(items) or any(not name.strip() for name in names):
            raise ValueError("Missing or repeated proposal identity")
        return cls(
            proposals=tuple(_neutral(p, names) for p in items),
            clarifications=original.clarifications,
        )

    def grounded(self) -> bool:
        """Screen empty support and broken references. People check entailment."""
        kinds = {item.id: item.kind for item in self.proposals}
        return all(_grounded(item, kinds) for item in self.proposals)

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

    def coverage(
        self, *, handoff: Stage, links: tuple[Link, ...], kinds: dict[tuple[str, str], Kind]
    ) -> bool:
        """Require complete review of every proposal, rule and clarification for credit."""
        for stage, view in (
            (handoff, self.handoff),
            (Stage.REVIEWED, self.reviewed),
            (Stage.REOPENED, self.reopened),
        ):
            if view is None or not view.grounded():
                return False
            selected = [link for link in links if link.stage == stage]
            if {(link.kind, link.position) for link in selected} != view.targets().keys():
                return False
            if any(kinds.get((link.question, link.observable)) != link.kind for link in selected):
                return False
        return self.reviewed == self.reopened
