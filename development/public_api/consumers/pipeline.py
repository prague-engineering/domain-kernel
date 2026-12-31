"""Inspect exact evidence through the public package under a controlled invocation."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, assert_type, final

import domain_kernel as dk

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    def open_fixture() -> AbstractAsyncContextManager[
        tuple[dk.EvidenceReader, dk.EvidenceManifest]
    ]:
        """The isolated verification harness supplies this fixture."""
        ...

    def open_strategy() -> AbstractAsyncContextManager[
        tuple[dk.DiscoveryInput, dk.ProposalValidator]
    ]:
        """Receive the controlled SDK invocation and the separate validation boundary."""
        ...


class Procurement:
    """Describe the purchase policy without calling an inference provider."""

    descriptor: dk.PipelineDescriptor = dk.PipelineDescriptor(
        name="procurement",
        version="1",
        kinds=(
            dk.DefinitionKind.CONCEPT,
            dk.DefinitionKind.RELATIONSHIP,
            dk.DefinitionKind.RULE,
            dk.DefinitionKind.ACCEPTANCE_CHECK,
        ),
    )

    async def discover(self, *, request: dk.DiscoveryInput) -> dk.ProposalBatch:
        """Read the authorized policy and leave the ambiguous supplier unresolved."""
        page = await request.reader.page(byte_limit=512)
        (policy,) = page.entries
        if not isinstance(policy.part, dk.ParsedText) or "order number" not in policy.part.text:
            raise RuntimeError("The procurement fixture requires the order policy.")
        (question,) = request.questions
        number = dk.AttributeDefinition.string(name="order-number", required=True)
        bodies: dict[str, tuple[str, dk.DefinitionBody]] = {
            "identifies": (
                "Each order identifies one supplier. A supplier may have many orders.",
                dk.RelationshipDefinition(
                    source_concept_id=request.local(key="order"),
                    target_concept_id=request.local(key="supplier"),
                    cardinality=dk.RelationshipCardinality(
                        outgoing=dk.CardinalityBounds(minimum=dk.Count(value=1)),
                        incoming=dk.CardinalityBounds(maximum=None),
                    ),
                ),
            ),
            "order": (
                "Purchase order identified by its order number.",
                dk.ConceptDefinition(
                    attributes=(number,),
                    keys=(dk.KeyDefinition(name="identity", attributes=(number.id,)),),
                ),
            ),
            "supplier": ("A supplier on the register.", dk.ConceptDefinition()),
            "review": (
                "A missing supplier requires manual review.",
                dk.RuleDefinition(statement="Refer orders without a supplier for review."),
            ),
            "check": (
                "Check the applicable supplier register.",
                dk.AcceptanceCheckDefinition(
                    statement=dk.MeaningText(value="Confirm that the supplier is registered."),
                    requirement=dk.CheckRequirement.REQUIRED,
                    predicate=dk.ManualCriterion(),
                ),
            ),
        }
        witness = policy.witness_id
        support = dk.ProposalAssertion(
            origin=dk.SourcedOrigin(basis=dk.EvidenceBasis.DOCUMENTED),
            groups=(dk.ProposalGroup(witnesses=(witness,)),),
            qualifications=(
                dk.Qualification(
                    kind=dk.QualificationKind.APPLICABILITY, clause="Domestic purchases only."
                ),
            ),
        )
        proposals = tuple(
            dk.DefinitionProposal(
                key=key,
                question_ids=(question.id,),
                content=dk.AuthoredContent(
                    name=key, display_name=key.title(), meaning=meaning, body=body
                ),
                support=support,
                citations=(dk.ProposalCitation(witness_id=witness),),
            )
            for key, (meaning, body) in bodies.items()
        )
        return dk.ProposalBatch(
            invocation_id=request.invocation_id,
            proposals=proposals,
            outcome=dk.ProposalOutcome.PARTIAL,
            dispositions=(
                dk.DiscoveryAnswer(
                    question_id=question.id,
                    status=dk.AnswerStatus.UNFINISHED,
                    proposal_keys=tuple(bodies),
                    reason="The supplier code is ambiguous.",
                    gap_ids=("code",),
                ),
            ),
            gaps=(
                dk.DiscoveryGap(
                    id="code",
                    question_id=question.id,
                    reason="Two suppliers use S1.",
                    clarification="Which supplier does S1 identify?",
                ),
            ),
            reported=dk.ReportedUsage(requests=0),
        )


async def propose(*, request: dk.DiscoveryInput, validator: dk.ProposalValidator) -> None:
    """Validate all five connected proposals together through the installed SDK."""
    expected = 5
    strategy: dk.DiscoveryPipeline = Procurement()
    strategy.descriptor.require_compatible()
    client = dk.Client(
        config=dk.ClientConfiguration(),
        integrations=dk.ClientIntegrations(discovery_pipeline=strategy),
    )
    report = client.inspect_configuration()
    _ = assert_type(report.discovery_reader, dk.PipelineDescriptor | None)
    _ = assert_type(report.supports_schema_discovery, bool | None)
    if (
        report.discovery_reader != strategy.descriptor
        or report.supports_schema_discovery is not None
    ):
        raise RuntimeError("The client lost the selected custom reader.")
    if {"litellm", "openai", "langgraph"}.intersection(sys.modules):
        raise RuntimeError("Client composition loaded an optional inference runtime.")
    if request.descriptor != strategy.descriptor or strategy.descriptor.declares_safe:
        raise RuntimeError("The default strategy must be compatible and unsafe to repeat.")
    for declaration in dk.ReinvocationSafety:
        identity = replace(strategy.descriptor, reinvocation_safety=declaration)
        if identity.declares_safe != (declaration is dk.ReinvocationSafety.SAFE):
            raise RuntimeError("Only explicit safety can be considered by the owner.")
    batch = await strategy.discover(request=request)
    result = await validator.validate(batch=batch)
    if (
        result.batch != batch
        or len(result.support) != expected
        or result.batch.reported != dk.ReportedUsage(requests=0)
        or not result.unsupported
        or not result.batch.gaps
        or result.batch.outcome is not dk.ProposalOutcome.PARTIAL
    ):
        raise RuntimeError("Expected five qualified proposals and an unresolved supplier.")


async def evidence(*, reader: dk.EvidenceReader, manifest: dk.EvidenceManifest) -> None:
    """Use only the public reader and detached manifest supplied by the owner."""
    (capture,) = manifest.captures
    page = await reader.page(capture_id=capture.id, byte_limit=256)
    (entry,) = page.entries
    if (
        page.status is not dk.EvidencePageStatus.COMPLETE
        or page.next_cursor is not None
        or entry.revision_id != capture.revision_id
        or not isinstance(entry.part, dk.ParsedText)
        or entry.part.text != "Suppliers notify buyers."
        or page.consumed_bytes != len(entry.part.text.encode())
    ):
        raise RuntimeError("The installed reader returned inconsistent evidence.")


@final
class Incomplete:
    """Supply invalid synthetic output to exercise one real compact retry."""

    supports_schema_discovery = True

    def __init__(self) -> None:
        """Keep an independent list of the effective host requests."""
        self.calls: list[dk.ModelRequest] = []

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        """Only the first response reports a measured token count."""
        self.calls.append(request)
        return dk.ModelResponse(
            output_json="{}",
            model_id="controlled",
            input_tokens=0 if len(self.calls) == 1 else None,
        )


async def attempt(*, model: dk.Model, run_id: dk.DiscoveryRunId) -> None:
    """Inspect two invalid attempts without supplying a model gateway."""
    history = await model.get_discovery_history(run_id=run_id)
    _ = assert_type(history, dk.DiscoveryHistory)
    (invocation,) = history.invocations
    (request,) = invocation.requests
    first, second = request.attempts
    if (
        history.run_id != run_id
        or not request.complete_history
        or request.unmatched_dispatch
        or first.id != second.predecessor_id
        or first.outcome != "invalid"
        or second.outcome != "invalid"
        or first.report.input_tokens != 0
        or second.report.input_tokens is not None
        or first.replay.available
        or second.replay.available
    ):
        raise RuntimeError("The installed SDK lost discovery correspondence.")


async def delivery(*, path: Path) -> None:
    """Create one disposable workspace with a synthetic, in-process host gateway."""
    provider = Incomplete()
    config = dk.ClientConfiguration(
        base_dir=path,
        model_gateway=dk.HostManagedGateway(integration_id="fixture", gateway=provider),
        inference=dk.InferencePolicy(max_attempts=2),
    )
    client = dk.Client(actor="depot", config=config)
    project = await client.create_project(name="delivery")
    source = await project.ingest_source(
        name="policy",
        source=dk.Statement(
            text="The depot records signed deliveries.",
            speaker=dk.Person(id=dk.PersonId(value="depot"), name="Ari", role="Clerk"),
            context="Incoming goods",
            form=dk.StatementForm.QUOTATION,
            intent=dk.StatementIntent.ASSERTION,
        ),
    )
    model = await project.create_model(
        name="receipts",
        description="Explain the delivery policy.",
        kind=dk.ModelKind.OBSERVED,
    )
    result = await model.discover(sources=[source.revision], idempotency_key="policy")
    reader = dk.Client(actor="depot", config=dk.ClientConfiguration(base_dir=path))
    reopened = await (await reader.get_project(name="delivery")).get_model(name="receipts")
    await attempt(model=reopened, run_id=result.id)
    first, second = provider.calls
    if first.context_json != second.context_json:
        raise RuntimeError("Retry metadata leaked into the effective context.")


async def main() -> None:
    """Exercise the reader, then verify that the retained handle has expired."""
    with TemporaryDirectory() as directory:
        await delivery(path=Path(directory))
    async with open_strategy() as (request, validator):
        await propose(request=request, validator=validator)
    async with open_fixture() as (reader, manifest):
        await evidence(reader=reader, manifest=manifest)
    try:
        _ = await reader.page(byte_limit=256)
    except dk.EvidenceReadError as error:
        if error.reason is dk.EvidenceReadReason.INVOCATION_REVOKED:
            return
        raise
    raise RuntimeError("Reader access survived invocation completion.")


if __name__ == "__main__":
    asyncio.run(main())
