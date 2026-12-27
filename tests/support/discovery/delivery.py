"""One real Word ingestion and a deterministic staged provider, usable without pytest."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override
from zipfile import ZipFile, ZipInfo

import domain_kernel as dk
from domain_kernel.configuration import DoclingParser, FilesystemReader, Parsers, Retention
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path

POLICY = "Delivery time is the time the recipient signs for the parcel."
REVISED = "Delivery time is the time the driver scans the parcel at the recipient\u2019s address."
MEANING = "The time the recipient signs for the parcel."


@dataclass(kw_only=True)
class Script(dk.ModelGateway):
    """Count entries before any possible provider result or failure."""

    stop: bool = False
    attempts: list[str] = field(default_factory=list)

    @override
    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        """Supply one cited concept and an unsupported claim that must be dropped."""
        stage = request.provider_stage
        self.attempts.append(str(stage))
        if self.stop:
            raise dk.InferenceError(message="Recorder reached")
        data: dict[str, object]
        if stage == "extract":
            claim = {
                "kind": "concept",
                "name": "delivery-time",
                "title": "Delivery time",
                "meaning": MEANING,
                "source": None,
                "target": None,
                "evidence": [{"citation": 1, "quote": POLICY}],
                "conditions": [],
                "exceptions": [],
            }
            data = {
                "claims": [
                    claim,
                    {
                        **claim,
                        "name": "unfounded",
                        "evidence": [{"citation": 1, "quote": "absent"}],
                    },
                ]
            }
        elif stage == "coverage":
            data = {"claims": []}
        elif stage == "verify":
            data = {"verdicts": [{"index": 0, "status": "supported", "reason": "Cited."}]}
        else:
            msg = f"Unexpected provider stage {stage}"
            raise AssertionError(msg)
        return dk.ModelResponse(model_id="local/delivery", output_json=json.dumps(data))


@dataclass(kw_only=True)
class Capture(dk.ModelGateway):
    """Retain the actual SDK request and the entire response, not a reconstruction."""

    gateway: dk.LangGraphDiscoveryGateway
    calls: list[tuple[dk.ModelRequest, dk.ModelResponse]] = field(default_factory=list)

    @override
    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        """Record the exact pair across the staged boundary."""
        result = await self.gateway.generate(request=request)
        self.calls.append((request, result))
        return result


def write_policy(*, path: Path, text: str) -> None:
    """Create an OOXML fixture with precisely one paragraph."""
    prefix = "http://schemas.openxmlformats.org"
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "w") as archive:
        archive.writestr(
            ZipInfo(filename="[Content_Types].xml"),
            "".join(
                (
                    f'<Types xmlns="{prefix}/package/2006/content-types">',
                    '<Default Extension="rels" ',
                    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                    '<Override PartName="/word/document.xml" ',
                    'ContentType="application/vnd.openxmlformats-',
                    'officedocument.wordprocessingml.document.main+xml"/></Types>',
                )
            ),
        )
        archive.writestr(
            ZipInfo(filename="_rels/.rels"),
            "".join(
                (
                    f'<Relationships xmlns="{prefix}/package/2006/relationships">',
                    '<Relationship Id="rId1" ',
                    f'Type="{prefix}/officeDocument/2006/relationships/officeDocument" ',
                    'Target="word/document.xml"/></Relationships>',
                )
            ),
        )
        archive.writestr(
            ZipInfo(filename="word/document.xml"),
            "".join(
                (
                    f'<w:document xmlns:w="{prefix}/wordprocessingml/2006/main"><w:body>',
                    f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p><w:sectPr/></w:body></w:document>",
                )
            ),
        )


async def delivery(
    *, workspace: Path, gateway: dk.LangGraphDiscoveryGateway
) -> tuple[dk.ModelRequest, dk.ModelResponse]:
    """Exercise proposal extraction and independently reopen the exact attributed evidence."""
    capture = Capture(gateway=gateway)
    path = workspace / "inputs/delivery-policy.docx"
    write_policy(path=path, text=POLICY)
    config = dk.ClientConfiguration(
        base_dir=workspace,
        model_gateway=fixture_gateway(capture),
        readers=[FilesystemReader(name="inputs", root="inputs")],
        parsers=Parsers(documents=DoclingParser()),
        retention=Retention(extracted_text=True),
    )
    project = await dk.Client(actor="depot", config=config).create_project(name="delivery")
    source = await project.ingest_source(name="policy", source=dk.Word(path=path.name))
    model = await project.create_model(
        name="delivery", kind=dk.ModelKind.OBSERVED, description="Delivery operations"
    )
    draft = await model.extract_proposals(source_revisions=[source.revision])
    (proposal,) = draft.proposals
    assert proposal.definition.name == "delivery-time"
    assert proposal.definition.meaning == MEANING
    (citation,) = proposal.definition.evidence
    assert citation.source == source.revision
    reopened = await dk.Client(actor="depot", config=config).get_project(name="delivery")
    assert (await reopened.get_evidence(evidence=citation)).excerpt == POLICY
    (pair,) = capture.calls
    assert pair[0].inputs[0].evidence[0] == citation
    assert "Delivery operations" in (pair[0].context_json or "")
    return pair


if __name__ == "__main__":
    import asyncio
    from pathlib import Path

    provider = Script()
    _ = asyncio.run(
        delivery(
            workspace=Path.cwd(),
            gateway=dk.LangGraphDiscoveryGateway(
                retain_responses=True,
                directory=Path.cwd() / "private",
                gateway=fixture_gateway(provider),
                profile="script",
                evidence_bound=False,
            ),
        )
    )
    assert provider.attempts == ["extract", "coverage", "verify"]
