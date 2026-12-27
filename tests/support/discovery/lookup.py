"""Current lookup requests and the immutable pre-cut answer and refusal fixture."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel

import domain_kernel as dk
from tests.support.discovery.make_request import make_request
from tests.support.inference import fixture_gateway


class LookupFixture(BaseModel):
    """Keep the former writer's checkpoint for negative controls only."""

    checkpoint_key: str
    checkpoint_digest: str
    checkpoint_json: str
    expected: dk.ModelResponse


def lookup_fixture() -> LookupFixture:
    """Verify the original bytes before comparing either the result or the old pointer."""
    path = (
        Path(__file__).parents[2]
        / "integration/discovery/infrastructure/fixtures/completed_graph_checkpoint.json"
    )
    raw = path.read_bytes()
    assert (
        sha256(raw).hexdigest()
        == "8ca8f9f4589214d5bcaddb1196e40cc4fae6cc9d58e485f804877c55a950aa27"
    )
    fixture = LookupFixture.model_validate_json(raw)
    assert sha256(fixture.checkpoint_json.encode()).hexdigest() == fixture.checkpoint_digest
    return fixture


def lookup_request(*, text: str = "This code locates a provision.") -> dk.ModelRequest:
    """Use exactly the original source identity, scope and request."""
    return make_request(
        name="lookup", text=text, scope="Understand lookup codes.", arm="pre-refactor"
    )


def lookup_claims() -> dict[str, object]:
    """Supply one valid concept and one ungrounded control."""
    claim = {
        "kind": "concept",
        "name": "lookup-code",
        "title": "Lookup code",
        "meaning": "A code locates a provision.",
        "source": None,
        "target": None,
        "evidence": [{"citation": 1, "quote": "This code locates a provision"}],
        "conditions": [],
        "exceptions": [],
    }
    return {
        "claims": [
            claim,
            {**claim, "name": "unfounded", "evidence": [{"citation": 1, "quote": "absent"}]},
        ]
    }


class _LookupStages:
    def __init__(self) -> None:
        self.attempts: list[str] = []

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        """Generate the pinned lookup answer through the current writer."""
        stage = request.provider_stage
        self.attempts.append(str(stage))
        result: dict[str, object]
        match stage:
            case "extract":
                result = lookup_claims()
            case "coverage":
                result = {"claims": []}
            case "verify":
                result = {"verdicts": [{"index": 0, "status": "supported", "reason": "Cited."}]}
            case _:
                msg = f"Unexpected lookup stage {stage}"
                raise AssertionError(msg)
        return dk.ModelResponse(output_json=json.dumps(result), model_id="local/test")


async def capture_lookup(directory: Path) -> tuple[dk.ModelRequest, dk.ModelResponse]:
    """Capture a new checkpoint and compare the entire response with an independent oracle."""
    request = lookup_request()
    script = _LookupStages()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=directory,
        profile="discovery-standards-v1",
        gateway=fixture_gateway(script),
        evidence_bound=False,
        verification="aggregate",
    )
    result = await gateway.generate(request=request)
    fixture = lookup_fixture()
    assert script.attempts == ["extract", "coverage", "verify"]
    assert result == fixture.expected
    assert not (directory / "checkpoints" / fixture.checkpoint_key).exists()
    return request, result
