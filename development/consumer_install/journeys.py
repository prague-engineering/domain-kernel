"""Exercise each installed integration before any test dependency is present."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import DropSchema

import domain_kernel as dk
from domain_kernel._database import PostgreSQLSettings, SchemaManager
from domain_kernel.configuration import (
    AwsDefaultChain,
    EntraClientSecret,
    Env,
    PostgreSQL,
    S3Reader,
    SharePointReader,
    SourceSelectionLimits,
)
from domain_kernel.shared.hashing import Hashing
from domain_kernel.sources.application.contracts import ReaderLocation
from domain_kernel.sources.infrastructure.aws import AwsCredentialSnapshot, S3Connection
from tests.support.discovery.delivery import POLICY, Script, delivery
from tests.support.discovery.make_request import make_request
from tests.support.inference import SYNTHETIC_LUNA, fixture_gateway


async def _postgres() -> None:
    dsn = os.environ["DK_TEST_POSTGRES_DSN"]
    schema = "dk_test_" + uuid4().hex
    config = dk.ClientConfiguration(
        base_dir=Path.cwd(),
        database=PostgreSQL(dsn=Env(env="DK_TEST_POSTGRES_DSN"), schema_name=schema),
    )
    engine = create_async_engine(
        make_url(dsn).set(drivername="postgresql+psycopg"), poolclass=NullPool, hide_parameters=True
    )
    try:
        await SchemaManager(settings=PostgreSQLSettings(dsn=dsn, schema=schema)).initialize()
        _ = await dk.Client(actor="reader", config=config).create_project(name="delivery")
        _ = await dk.Client(actor="reader", config=config).get_project(name="delivery")
    finally:
        try:
            async with engine.begin() as conn:
                _ = await conn.execute(DropSchema(schema, cascade=True, if_exists=True))
        finally:
            await engine.dispose()


class _Credentials:
    def get_credentials(self) -> AwsCredentialSnapshot:
        """Supply synthetic credentials only."""
        return AwsCredentialSnapshot(
            access_key_id=SecretStr("fixture"), secret_access_key=SecretStr("fixture")
        )

    def get_token(self, *, scope: str) -> SecretStr:
        """Return a synthetic Graph token."""
        if scope != "https://graph.microsoft.com/.default":
            raise ValueError("Unexpected Graph scope")
        return SecretStr("fixture")


async def _s3() -> None:
    from botocore.stub import Stubber  # noqa: PLC0415 - S3 only

    config = S3Reader(
        name="inputs",
        bucket="sources-test",
        prefix="manuals/",
        region="eu-central-1",
        credentials=AwsDefaultChain(),
    )
    with (
        S3Connection(config=config, credentials=_Credentials(), client=None).open() as api,
        Stubber(api) as stub,
    ):
        stub.add_response(
            "list_objects_v2",
            {"IsTruncated": False, "Contents": []},
            {"Bucket": "sources-test", "Prefix": "manuals/", "Delimiter": "/", "MaxKeys": 1},
        )
        page = await dk.S3ReaderAdapter(config=config, client=api).list_children(
            location=ReaderLocation(reader="inputs", path="."),
            limits=SourceSelectionLimits(),
            limit=1,
        )
        stub.assert_no_pending_responses()
        if page.items:
            raise ValueError("Unexpected S3 listing")


async def _sharepoint() -> None:
    import httpx  # noqa: PLC0415 - SharePoint only

    def respond(request: httpx.Request) -> httpx.Response:
        if request.headers["Authorization"] != "Bearer fixture" or not request.url.path.endswith(
            "/items/approved/children"
        ):
            raise ValueError("Unexpected Graph request")
        return httpx.Response(200, json={"value": []})

    config = SharePointReader(
        name="inputs",
        drive_id="drive",
        root_item_id="approved",
        credentials=EntraClientSecret(
            tenant_id="tenant", client_id="client", client_secret=Env(env="GRAPH_TEST_SECRET")
        ),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        page = await dk.SharePointReaderAdapter(
            config=config, credentials=_Credentials(), client=http
        ).list_children(
            location=ReaderLocation(reader="inputs", path="."), limits=SourceSelectionLimits()
        )
        if page.items:
            raise ValueError("Unexpected Graph listing")


def _structural(extra: str) -> None:
    iri = dk.Iri(value="https://example.org/depot/")
    if extra == "ontology":
        payload = b"<https://example.org/Depot> a <http://www.w3.org/2002/07/owl#Class> ."
        pin = dk.OntologyDocumentPin(
            document_iri=iri, content_hash=Hashing.hash_bytes(content=payload)
        )
        doc = dk.OntologyDocument(syntax=dk.OntologySyntax.TURTLE, pin=pin, payload=payload)
        (loaded,) = dk.load_ontology(document=doc).documents
        if not loaded.terms:
            raise ValueError("Missing Depot term")
    elif extra == "linkml":
        bundle = dk.DomainModelBundle.deserialize(payload=Path("authored.json").read_bytes())
        if not dk.project_linkml(bundle=bundle, base_iri=iri).schema.payload:
            raise ValueError("Empty LinkML projection")
    elif dk.RapidFuzzSimilarityScorer().score(left="depot", right="depot") != 1.0:
        raise ValueError("Expected identical lexical inputs")


async def _discovery(extra: str) -> None:
    script = Script()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=Path.cwd() / extra,
        profile="script",
        gateway=fixture_gateway(script),
        evidence_bound=False,
    )
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm="script")
    if extra == "documents":
        _ = await delivery(workspace=Path.cwd(), gateway=gateway)
    elif extra == "discovery-workflow":
        result = await gateway.generate(request=request)
        if (
            await gateway.generate(request=request) != result
            or "delivery-time" not in result.output_json
        ):
            raise ValueError("Unexpected staged response")
    else:
        response = {
            "model": "luna",
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        }
        with patch("litellm.acompletion", new_callable=AsyncMock, return_value=response) as call:
            try:
                _ = await dk.LiteLLMGateway(
                    access=replace(SYNTHETIC_LUNA, state_directory=Path.cwd() / "private"),
                    api_key="fixture",
                    reasoning_effort="xhigh",
                ).generate(request=request)
            except dk.DispatchDeniedError as exc:
                if "verifiable" not in str(exc):
                    raise
            else:
                raise ValueError("Unverified scripted response accepted")
            call.assert_awaited_once()
        return
    if script.attempts != ["extract", "coverage", "verify"]:
        raise ValueError("Unexpected staged calls")


async def main() -> None:
    """Publish only completed, local observations before adding the harness."""
    exercised: list[str] = []
    for extra in sys.argv[1:]:
        match extra:
            case "postgres":
                await _postgres()
            case "s3":
                await _s3()
            case "sharepoint":
                await _sharepoint()
            case "matching" | "linkml" | "ontology":
                _structural(extra)
            case "inference" | "discovery-workflow" | "documents":
                await _discovery(extra)
            case _:
                raise ValueError("Unknown pristine journey: " + extra)
        exercised.append(extra)
    _ = sys.stdout.write(json.dumps(exercised))


if __name__ == "__main__":
    asyncio.run(main())
