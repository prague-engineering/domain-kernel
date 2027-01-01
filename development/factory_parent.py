"""Evaluate one proposed same-parent step offline. Never execute it."""

import json
import sys
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

type Text = Annotated[str, Field(pattern=r"^\S+$")]
type Sha = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
type Result = Sha | Literal["pending", "running", "failed", "cancelled"]
type Record = dict[str, object]
type Interval = Annotated[list[int], Field(min_length=2, max_length=2)]
MAX_ROUNDS = 3
DRAFT_SECONDS = 3600
TOTAL_SECONDS = 4 * DRAFT_SECONDS


class _Input(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True, extra="forbid")


class _Delivery(_Input):
    base: Sha
    commit: Sha
    reviewer: Text
    acceptor: Text
    focused: Result
    review: Result
    acceptance: Result
    rounds: int = Field(ge=0, lt=MAX_ROUNDS)

    @property
    def accepted(self) -> bool:
        return self.review == self.acceptance == self.commit

    @property
    def reviewing(self) -> bool:
        return (
            self.review in ("running", self.commit)
            and self.acceptance in ("running", "pending", self.commit)
            and "running" in (self.review, self.acceptance)
        )


class _Child(_Input):
    id: Text
    parent: Text
    owner: Text
    related: bool
    ready: bool
    authorized: bool
    frozen: bool
    contract: Text
    external_clear: bool
    blocked: bool
    requires: list[Text]
    delivery: _Delivery | None = None

    def admit(self, parent: str, earlier: set[str]) -> None:
        if not (
            self.id != parent
            and self.parent == parent
            and self.related
            and self.ready
            and self.authorized
            and self.frozen
            and self.external_clear
            and not self.blocked
        ):
            msg = f"unsafe admission: {self.id}"
            raise ValueError(msg)
        if self.id in earlier or not earlier.issuperset(self.requires):
            msg = f"duplicate or unordered child: {self.id}"
            raise ValueError(msg)


class _CI(_Input):
    head: Sha
    tested: Sha
    merge: Sha | None = None
    status: Literal["running", "passed", "failed", "cancelled"]
    equivalent: bool
    jobs: Text
    full: bool
    blockers: list[Text] = Field(default_factory=list)


class _CombinedFailure(_Input):
    head: Sha
    round: int = Field(ge=1, le=MAX_ROUNDS)
    blockers: list[Text] = Field(min_length=1)


class _Fix(_Input):
    child: Text
    workspace: Text
    paths: list[Text] = Field(min_length=1)


class _Snapshot(_Input):
    action: Literal["start", "checkpoint", "fix", "complete", "hold"] = "hold"
    resume: bool
    active: Text | None
    base: Sha
    parent: Text
    limits_clear: bool
    children: list[_Child] = Field(min_length=2)
    elapsed: int = Field(ge=0)
    work: list[Interval]
    waiting: list[Interval]
    authorized_pr: bool = False
    draft: bool = False
    ci: _CI | None = None
    superseded: Sha | None = None
    recovery: Sha | None = None
    precommit: Sha | None = None
    explainer: Sha | None = None
    local_sdk: Sha | None = None
    combined_reviewer: Text | None = None
    parent_acceptor: Text | None = None
    combined_review: Sha | None = None
    combined_failure: _CombinedFailure | None = None
    combined_rounds: int = Field(default=0, ge=0, le=MAX_ROUNDS)
    parent_acceptance: Sha | None = None
    criteria: dict[Text, Sha] = Field(default_factory=dict)
    merge_clear: Sha | None = None
    fixes: list[_Fix] = Field(default_factory=list)

    def metrics(self) -> Record:
        events: dict[int, list[int]] = {}
        for index, spans in enumerate((self.work, self.waiting)):
            for start, end in spans:
                if not 0 <= start < end <= self.elapsed:
                    raise ValueError("invalid interval")
                events.setdefault(start, [0, 0])[index] += 1
                events.setdefault(end, [0, 0])[index] -= 1
        previous = busy = waiting = overlap = worked = 0
        for time, (work_delta, wait_delta) in sorted(events.items()):
            if busy:
                worked += time - previous
                if waiting:
                    overlap += time - previous
            busy += work_delta
            waiting += wait_delta
            previous = time
        return {"elapsed": self.elapsed, "idle": self.elapsed - worked, "overlap": overlap}

    def chain(self) -> list[_Delivery]:
        if len({child.contract for child in self.children}) != len(self.children):
            raise ValueError("duplicate contract")
        owners = {child.owner for child in self.children}
        if owners.intersection((self.combined_reviewer, self.parent_acceptor)):
            raise ValueError("combined self-review")
        earlier: set[str] = set()
        revisions = {self.base}
        chain: list[_Delivery] = []
        head = self.base
        for index, child in enumerate(self.children):
            child.admit(self.parent, earlier)
            earlier.add(child.id)
            if delivery := child.delivery:
                if owners.intersection((delivery.reviewer, delivery.acceptor)):
                    raise ValueError("child self-review")
                if not delivery.rounds and delivery.review != "pending":
                    raise ValueError("missing child review round")
                if index != len(chain) or delivery.base != head or delivery.commit in revisions:
                    raise ValueError("rebuild downstream chain")
                head = delivery.commit
                revisions.add(head)
                chain.append(delivery)
        if len(chain) > 1 and not self.draft:
            raise ValueError("missing first checkpoint")
        self.validate_checkpoint(head, revisions)
        return chain

    def validate_checkpoint(self, head: str, revisions: set[str]) -> None:
        target = self.ci.head if self.ci and self.ci.status == "cancelled" else head
        if self.recovery and (
            self.action != "checkpoint" or not self.draft or self.recovery != target
        ):
            raise ValueError("invalid recovery revision")
        if self.draft and not (self.authorized_pr and self.ci):
            raise ValueError("missing draft authorization or CI")
        if self.ci and self.ci.tested not in (self.ci.head, self.ci.merge):
            raise ValueError("unverified CI revision")
        if self.superseded and not (
            self.action == "checkpoint"
            and self.ci
            and self.superseded == self.ci.head
            and self.superseded not in revisions
            and self.recovery == head
        ):
            raise ValueError("invalid superseded checkpoint")
        if self.ci and (
            not self.draft or (self.ci.head not in revisions - {self.base} and not self.superseded)
        ):
            raise ValueError("unrecognized checkpoint")

    def attributed_blockers(self, chain: list[_Delivery]) -> set[str]:
        blockers: set[str] = set()
        if self.ci and self.ci.blockers:
            if self.ci.status != "failed":
                raise ValueError("CI did not fail")
            for child in self.children:
                if child.delivery and child.id in self.ci.blockers:
                    blockers.add(child.id)
                if child.delivery and child.delivery.commit == self.ci.head:
                    break
            if len(blockers) != len(self.ci.blockers):
                raise ValueError("invalid CI attribution")
        if failure := self.combined_failure:
            if not (
                len(chain) == len(self.children)
                and failure.head == chain[-1].commit
                and failure.round == self.combined_rounds
                and self.combined_reviewer
                and self.combined_review is None
                and {child.id for child in self.children}.issuperset(failure.blockers)
            ):
                raise ValueError("invalid combined failure")
            blockers.update(failure.blockers)
        return blockers

    def checkpoint_size(self) -> int:
        if not self.ci:
            raise ValueError("missing checkpoint")
        for size, child in enumerate(self.children, start=1):
            if child.delivery and child.delivery.commit == self.ci.head:
                return size
        raise ValueError("checkpoint outside chain")

    def isolated(self, blockers: set[str]) -> bool:
        safe: set[str] = set()
        fixable: set[str] = set()
        paused = 0
        if self.ci and self.ci.status in ("cancelled", "failed") and not self.ci.blockers:
            paused = self.checkpoint_size()
        for child in self.children[paused:]:
            delivery = child.delivery
            if not delivery or not safe.issuperset(child.requires):
                continue
            if child.id in blockers or "failed" in (
                delivery.review,
                delivery.focused,
                delivery.acceptance,
            ):
                fixable.add(child.id)
            elif delivery.focused == delivery.commit and (delivery.accepted or delivery.reviewing):
                safe.add(child.id)
        targets = {fix.child for fix in self.fixes}
        paths = [path for fix in self.fixes for path in fix.paths]
        return (
            bool(targets)
            and targets <= fixable
            and len(targets) == len(self.fixes)
            and len({fix.workspace for fix in self.fixes}) == len(targets)
            and len(set(paths)) == len(paths)
            and all(part not in ("", ".", "..") for path in paths for part in path.split("/"))
            and len({c.owner for c in self.children if c.id in targets}) == len(targets)
        )

    def startable(self, chain: list[_Delivery]) -> bool:
        if len(chain) == len(self.children) or self.combined_rounds:
            return False
        for index, delivery in enumerate(chain):
            if not delivery.accepted and not (index == len(chain) - 1 and delivery.reviewing):
                return False
        return not chain or (
            self.ci is not None
            and (
                self.ci.status == "passed"
                or (self.ci.status == "running" and self.ci.head == chain[-1].commit)
            )
        )

    def checkpoint(self, chain: list[_Delivery], head: str) -> bool:
        if not self.authorized_pr or self.precommit != head or self.explainer != head:
            return False
        if not self.draft:
            first = chain[0]
            return (
                len(chain) == 1
                and first.review in ("pending", "running", head)
                and first.acceptance in ("pending", "running", head)
            )
        if any(not (item.accepted or item.reviewing) for item in chain):
            return False
        if not self.ci or self.ci.status == "running":
            return False
        if self.ci.status != "passed":
            return self.recovery == head and (self.ci.status == "cancelled" or self.ci.head != head)
        return self.ci.head != head and (len(chain) == len(self.children) or self.recovery == head)

    def complete(self, head: str, chain: list[_Delivery]) -> Record:
        if not (
            self.ci
            and self.ci.head == head
            and self.ci.full
            and self.ci.status == "passed"
            and self.combined_reviewer
            and self.parent_acceptor
            and self.combined_review == self.parent_acceptance == self.merge_clear == head
            and self.precommit == self.explainer == head
            and self.criteria == {child.id: head for child in self.children}
            and all(item.accepted for item in chain)
            and self.combined_rounds >= 1
        ):
            raise ValueError("incomplete final evidence")
        reuse = self.ci.equivalent and self.ci.tested == head
        if not reuse and self.local_sdk != head:
            raise ValueError("local SDK gap")
        return {"decision": "complete", "sdk": "reuse" if reuse else "local"}

    def check_rounds(self, chain: list[_Delivery], head: str) -> None:
        rerun = (
            self.action == "checkpoint"
            and self.ci is not None
            and self.ci.status == "cancelled"
            and self.ci.head == self.recovery == head
            and len(chain) == len(self.children)
            and self.combined_review == head
            and self.combined_reviewer is not None
            and self.combined_rounds > 0
            and all(item.accepted for item in chain)
        )
        reserve = 0 if self.action == "complete" or rerun else 1
        if any(item.rounds + self.combined_rounds + reserve > MAX_ROUNDS for item in chain):
            raise ValueError("review limit reached")

    def decide(self) -> Record:
        chain = self.chain()
        if not self.resume or not self.limits_clear or self.active or self.action == "hold":
            raise ValueError("paused or writer active")
        if self.elapsed >= (TOTAL_SECONDS if self.draft else DRAFT_SECONDS):
            raise ValueError("time limit reached")
        head = chain[-1].commit if chain else self.base
        finished = len(chain) == len(self.children)
        self.check_rounds(chain, head)
        blockers = self.attributed_blockers(chain)
        if self.action == "fix" and self.isolated(blockers):
            return {"decision": "fix"}
        if self.action == "checkpoint" and self.ci and self.ci.status == "cancelled":
            size = self.checkpoint_size()
            chain = chain[:size]
            head = self.ci.head
            blockers.intersection_update(child.id for child in self.children[:size])
        if blockers:
            raise ValueError("unresolved blockers")
        if self.fixes or any(item.focused != item.commit for item in chain):
            raise ValueError("resolve fixes and rerun focused checks")
        if self.action == "start" and self.startable(chain):
            return {"decision": "start", "child": self.children[len(chain)].id}
        if self.action == "checkpoint" and chain and self.checkpoint(chain, head):
            return {"decision": "checkpoint"}
        if self.action == "complete" and finished:
            return self.complete(head, chain)
        raise ValueError("step not eligible")


def _unique(pairs: list[tuple[str, object]]) -> Record:
    result: Record = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def evaluate(raw: str) -> Record:
    """Return advisory JSON for one strict snapshot, holding on invalid input."""
    metrics: Record = {}
    try:
        state = _Snapshot.model_validate(json.loads(raw, object_pairs_hook=_unique))
        metrics = state.metrics()
        return {**metrics, **state.decide()}
    except (ValueError, RecursionError) as error:
        return {**metrics, "decision": "hold", "reason": str(error).splitlines()[0]}


if __name__ == "__main__":
    result = evaluate(sys.stdin.read())
    _ = sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
    sys.exit(1 if result["decision"] == "hold" else 0)
