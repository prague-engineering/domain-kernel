"""Run the post-coverage reader in a new interpreter with no capture journal."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import domain_kernel as dk
from tests.support.discovery.delivery import POLICY, Script
from tests.support.discovery.handlers import traced_handlers
from tests.support.discovery.make_request import make_request
from tests.support.inference import fixture_gateway


async def resume(directory: Path) -> None:
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm="resume")
    provider = Script()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=directory,
        profile="policy",
        gateway=fixture_gateway(provider),
        evidence_bound=False,
    )
    with traced_handlers() as trace:
        response = await gateway.generate(request=request)
    assert trace == ["verify", "repair", "reconcile", "edges"]
    assert provider.attempts == ["verify"]
    assert "delivery-time" in response.output_json
    _ = sys.stdout.write(json.dumps({"handlers": trace, "attempts": provider.attempts}))


if __name__ == "__main__":
    source = Path(sys.argv[1])
    assert not list(source.glob("*.sqlite3*"))
    asyncio.run(resume(source))
