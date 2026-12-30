"""Verify actual provider requests without using account credentials."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from importlib.util import find_spec
from io import BytesIO
from threading import Event
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr

import domain_kernel as dk
from domain_kernel import (
    ProjectId,
    SourceId,
    SourceReadError,
    SourceRevision,
    SourceRevisionId,
    SourceRevisionMismatchError,
)
from domain_kernel.configuration import (
    AwsDefaultChain,
    EntraClientSecret,
    Env,
    S3Reader,
    SharePointReader,
    SourceSelectionLimits,
)
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.sources.application.contracts import ReaderLocation, SourceEntryKind
from domain_kernel.sources.domain.models import ProcessingLimits
from domain_kernel.sources.infrastructure.aws import (
    AwsCredentialSnapshot,
    S3Connection,
    run_s3_request,
)
from domain_kernel.sources.infrastructure.sqlite_sources import SQLiteSources
from tests.support.document_parser import TextParser

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from httpx import Request, Response
    from mypy_boto3_s3 import S3Client

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_CONTENT = b"Reviewed legal source bytes.\n"
_LIMITS = ProcessingLimits(
    max_source_bytes=256,
    max_concurrent_sources=1,
    max_expanded_bytes=512,
    max_pages=10,
)
_ETAG = '"opaque-etag"'
_S3_KEY = "manuals/ai-act.pdf"


class _AwsCredentials:
    def get_credentials(self) -> AwsCredentialSnapshot:
        return AwsCredentialSnapshot(
            access_key_id=SecretStr("stubbed"),
            secret_access_key=SecretStr("stubbed"),
        )


@pytest.fixture
def s3_config() -> S3Reader:
    return S3Reader(
        name="inputs",
        bucket="sources-test",
        prefix="manuals/",
        region="eu-central-1",
        credentials=AwsDefaultChain(),
    )


@pytest.fixture
def s3_api(*, s3_config: S3Reader) -> Generator[S3Client]:
    if find_spec("boto3") is None:
        pytest.skip("Install the s3 extra.")
    with S3Connection(
        config=s3_config, credentials=_AwsCredentials(), client=None
    ).open() as client:
        yield client


@pytest.mark.parametrize(
    "maximum",
    [
        pytest.param(_LIMITS.max_source_bytes, id="configured"),
        pytest.param(len(_CONTENT), id="exact-size"),
        pytest.param(sys.maxsize, id="platform-maximum"),
    ],
)
async def test_s3_pages_and_reads_the_inspected_version(
    *, s3_api: S3Client, s3_config: S3Reader, maximum: int
) -> None:
    from botocore.response import StreamingBody  # noqa: PLC0415 - Optional provider fixture.
    from botocore.stub import Stubber  # noqa: PLC0415 - Optional provider fixture.

    from domain_kernel import S3ReaderAdapter  # noqa: PLC0415 - Optional provider fixture.

    service = s3_api
    config = s3_config
    reader = S3ReaderAdapter(config=config, client=service)
    folder = ReaderLocation(reader="inputs", path=".")
    limits = SourceSelectionLimits()
    listing = {"Bucket": "sources-test", "Prefix": "manuals/", "Delimiter": "/", "MaxKeys": 1}
    target = {"Bucket": "sources-test", "Key": _S3_KEY}
    with Stubber(service) as stub:
        stub.add_response(
            "list_objects_v2",
            {
                "IsTruncated": True,
                "NextContinuationToken": "next",
                "Contents": [{"Key": _S3_KEY, "ETag": _ETAG, "Size": len(_CONTENT)}],
            },
            listing,
        )
        stub.add_response(
            "list_objects_v2",
            {"IsTruncated": False, "CommonPrefixes": [{"Prefix": "manuals/updates/"}]},
            {**listing, "ContinuationToken": "next"},
        )
        stub.add_response(
            "head_object",
            {"ETag": _ETAG, "VersionId": "first-version", "ContentLength": len(_CONTENT)},
            target,
        )
        stub.add_response(
            "get_object",
            {
                "ETag": _ETAG,
                "VersionId": "first-version",
                "ContentLength": len(_CONTENT),
                "Body": StreamingBody(BytesIO(_CONTENT), len(_CONTENT)),
            },
            {**target, "VersionId": "first-version", "IfMatch": _ETAG},
        )
        first = await reader.list_children(location=folder, limits=limits, limit=1)
        assert first.next_cursor is not None
        with pytest.raises(StaleStateError):
            _ = await reader.list_children(
                location=ReaderLocation(reader="inputs", path="other"),
                limits=limits,
                limit=1,
                cursor=first.next_cursor,
            )
        with pytest.raises(StaleStateError):
            _ = await reader.list_children(
                location=folder, limits=limits, limit=2, cursor=first.next_cursor
            )
        second = await reader.list_children(
            location=folder, limits=limits, limit=1, cursor=first.next_cursor
        )
        (file,) = first.items
        (child,) = second.items
        assert file.location.path == "ai-act.pdf"
        assert child.location.path == "updates"
        assert child.kind is SourceEntryKind.FOLDER
        assert second.next_cursor is None
        async with reader.open(
            location=file.location,
            limits=replace(_LIMITS, max_source_bytes=maximum),
            expected_entry=file,
        ) as acquired:
            assert acquired.stream.read() == _CONTENT
            assert acquired.content_hash == Hashing.hash_bytes(content=_CONTENT)
            historical = SourceRevision(
                project_id=ProjectId(value="project"),
                source_id=SourceId(value="source"),
                revision_id=SourceRevisionId(value=acquired.content_hash.value),
                origin=acquired.origin,
                byte_length=acquired.byte_length,
            )
        stub.add_response(
            "head_object",
            {"ETag": '"other"', "VersionId": "first-version", "ContentLength": len(_CONTENT)},
            {**target, "VersionId": "first-version"},
        )
        with pytest.raises(SourceRevisionMismatchError):
            async with reader.open(location=file.location, limits=_LIMITS, expected=historical):
                pytest.fail("The same version ID must still match its original listing ETag.")
        stub.add_client_error(
            "head_object",
            service_error_code="NoSuchVersion",
            http_status_code=404,
            expected_params={**target, "VersionId": "first-version"},
        )
        with pytest.raises(SourceRevisionMismatchError):
            async with reader.open(location=file.location, limits=_LIMITS, expected=historical):
                pytest.fail("An expired revision must not fall back to the latest object.")
        stub.assert_no_pending_responses()


class _Token:
    def get_token(self, *, scope: str) -> SecretStr:
        assert scope == "https://graph.microsoft.com/.default"
        return SecretStr("graph-test-bearer")


@pytest.mark.parametrize("outside_host", [False, True])
async def test_graph_download_keeps_credentials_at_graph(*, outside_host: bool) -> None:
    if find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    import httpx  # noqa: PLC0415 - Optional provider fixture.

    from domain_kernel import SharePointReaderAdapter  # noqa: PLC0415 - Optional provider fixture.

    received: list[str] = []
    paths: list[str] = []
    updated = False

    def respond(request: Request) -> Response:
        received.append(request.url.host)
        if request.url.host == "publisher.sharepoint.com":
            assert "Authorization" not in request.headers
            return httpx.Response(200, content=_CONTENT)
        assert request.headers["Authorization"] == "Bearer graph-test-bearer"
        resource = request.url.path
        paths.append(resource)
        if resource.endswith(("/items/record/content", "/items/record/versions/3.0/content")):
            host = "other.sharepoint.com" if outside_host else "publisher.sharepoint.com"
            return httpx.Response(
                302,
                headers={"Location": f"https://{host}/download?signature=test"},
            )
        if resource.endswith("/items/record/versions"):
            return httpx.Response(200, json={"value": [{"id": "4.0" if updated else "3.0"}]})
        if resource.endswith("/items/approved:/shortcut.pdf"):
            return httpx.Response(
                200,
                json={
                    "id": "shortcut",
                    "name": "shortcut.pdf",
                    "eTag": _ETAG,
                    "size": len(_CONTENT),
                    "remoteItem": {"id": "record", "parentReference": {"driveId": "drive"}},
                    "parentReference": {"driveId": "drive", "id": "approved"},
                },
            )
        assert resource.endswith("/items/approved:/ai-act.pdf")
        return httpx.Response(
            200,
            json={
                "id": "record",
                "name": "ai-act.pdf",
                "eTag": '"updated"' if updated else _ETAG,
                "size": len(_CONTENT),
                "file": {"mimeType": "application/pdf"},
                "webUrl": "https://publisher.sharepoint.com/sites/example/ai-act.pdf",
                "parentReference": {"driveId": "drive", "id": "approved"},
            },
        )

    config = SharePointReader(
        name="evidence",
        drive_id="drive",
        root_item_id="approved",
        credentials=EntraClientSecret(
            tenant_id="tenant", client_id="client", client_secret=Env(env="GRAPH_TEST_SECRET")
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond),
        headers={"Authorization": "Bearer host-default"},
    ) as client:
        reader = SharePointReaderAdapter(config=config, credentials=_Token(), client=client)
        location = ReaderLocation(reader="evidence", path="ai-act.pdf")
        if outside_host:
            with pytest.raises(SourceReadError, match="outside the item's SharePoint host"):
                async with reader.open(location=location, limits=_LIMITS):
                    pytest.fail("Reject a cross-tenant redirect before opening bytes.")
        else:
            async with reader.open(location=location, limits=_LIMITS) as acquired:
                assert acquired.stream.read() == _CONTENT
                assert acquired.content_hash == Hashing.hash_bytes(content=_CONTENT)
                pinned = SourceRevision(
                    project_id=ProjectId(value="project"),
                    source_id=SourceId(value="source"),
                    revision_id=SourceRevisionId(value=acquired.content_hash.value),
                    origin=acquired.origin,
                    byte_length=acquired.byte_length,
                )
            updated = True
            current = dk.SourceEntry(
                location=location,
                kind=SourceEntryKind.FILE,
                provider_scope=reader.provider_scope,
                provider_item_id="record",
                provider_version='"updated"',
            )
            with pytest.raises(SourceRevisionMismatchError):
                async with reader.open(
                    location=location, limits=_LIMITS, expected=pinned, expected_entry=current
                ):
                    pytest.fail("The new listing cannot authorize opening an earlier version.")
            async with reader.open(
                location=location, limits=_LIMITS, expected=pinned
            ) as historical:
                assert historical.stream.read() == _CONTENT
                assert historical.origin.provider_version == acquired.origin.provider_version
            assert paths[-1].endswith("/items/record/versions/3.0/content")
        before_link = len(paths)
        with pytest.raises(SourceReadError, match="shortcuts"):
            async with reader.open(
                location=ReaderLocation(reader="evidence", path="shortcut.pdf"), limits=_LIMITS
            ):
                pytest.fail("A shortcut cannot authorize opening its target.")
        assert len(paths) == before_link + 1
        assert paths[-1].endswith("/items/approved:/shortcut.pdf")
        assert not client.is_closed
    assert received.count("publisher.sharepoint.com") == (0 if outside_host else 2)
    assert "other.sharepoint.com" not in received


async def test_graph_cancellation_releases_the_request_without_closing_borrowed_client() -> None:
    if find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    import httpx  # noqa: PLC0415 - Optional provider fixture.

    from domain_kernel import SharePointReaderAdapter  # noqa: PLC0415 - Optional provider fixture.

    started = asyncio.Event()
    released = asyncio.Event()

    async def respond(request: Request) -> Response:
        assert request.url.path.endswith("/items/approved/children")
        started.set()
        try:
            await asyncio.Future[None]()
        finally:
            released.set()
        raise AssertionError("The host cancelled this outstanding request.")

    config = SharePointReader(
        name="evidence",
        drive_id="drive",
        root_item_id="approved",
        credentials=EntraClientSecret(
            tenant_id="tenant", client_id="client", client_secret=Env(env="GRAPH_TEST_SECRET")
        ),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        reader = SharePointReaderAdapter(config=config, credentials=_Token(), client=client)
        task = asyncio.create_task(
            reader.list_children(
                location=ReaderLocation(reader="evidence", path="."), limits=SourceSelectionLimits()
            )
        )
        _ = await asyncio.wait_for(started.wait(), timeout=5)
        _ = task.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await task
        assert released.is_set()
        assert not client.is_closed


async def test_entra_authentication_uses_the_tenant_and_sanitizes_provider_failures() -> None:
    if find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    from urllib.parse import parse_qs  # noqa: PLC0415 - Credential fixture.

    import httpx  # noqa: PLC0415 - Optional provider fixture.

    from domain_kernel import EntraClientCredentials  # noqa: PLC0415 - Optional provider fixture.

    requests: list[Request] = []

    def respond(request: Request) -> Response:
        requests.append(request)
        assert request.url.host == "login.microsoftonline.com"
        assert request.url.path == "/test-tenant/oauth2/v2.0/token"
        assert "Authorization" not in request.headers
        form = parse_qs(request.read().decode())
        assert form["scope"] == ["https://graph.microsoft.com/.default"]
        assert form["client_secret"] == ["mocked-input-only"]
        return httpx.Response(401, json={"error_description": "provider-internal-details"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        provider = EntraClientCredentials(
            tenant_id="test-tenant",
            client_id="test-client",
            client_secret=SecretStr("mocked-input-only"),
            client=transport,
        )
        assert requests == []
        with pytest.raises(SourceReadError, match="configured Entra credentials") as error:
            _ = provider.get_token(scope="https://graph.microsoft.com/.default")
        assert "provider-internal-details" not in str(error.value)
        assert len(requests) == 1
        assert not transport.is_closed


async def test_s3_artifact_recovers_only_the_exact_conditional_write(
    *,
    s3_api: S3Client,
) -> None:
    from base64 import b64encode  # noqa: PLC0415 -- Provider contract fixture.

    from botocore.response import StreamingBody  # noqa: PLC0415 -- Selected optional provider.
    from botocore.stub import Stubber  # noqa: PLC0415 -- Selected optional provider.

    from domain_kernel import (  # noqa: PLC0415 -- Selected optional provider.
        ArtifactConflictError,
        ArtifactWriteRequest,
        ProjectId,
        S3ArtifactStore,
    )
    from domain_kernel.configuration import S3Store  # noqa: PLC0415
    from domain_kernel.shared.domain.codecs.record_codec import RecordCodec  # noqa: PLC0415

    request = ArtifactWriteRequest(
        project_id=ProjectId(value="recruitment"),
        model_id=None,
        store="artifacts",
        key="projects/recruitment/model.json",
        media_type="application/json",
        expected_hash=Hashing.hash_bytes(content=_CONTENT),
    )
    stored = S3ArtifactStore(
        config=S3Store(
            name="artifacts",
            bucket="outputs-test",
            prefix="approved/",
            credentials=AwsDefaultChain(),
        ),
        client=s3_api,
    )
    target = {"Bucket": "outputs-test", "Key": "approved/projects/recruitment/model.json"}
    identity = Hashing.hash_bytes(
        content=RecordCodec.encode(value=request, root_type=ArtifactWriteRequest)
    ).value
    checksum = b64encode(
        bytes.fromhex(request.expected_hash.value.removeprefix("sha256:"))
    ).decode()
    metadata = {"dk-request-hash": identity}
    parameters = {
        **target,
        "Body": _CONTENT,
        "ContentLength": len(_CONTENT),
        "ContentType": request.media_type,
        "IfNoneMatch": "*",
        "ChecksumSHA256": checksum,
        "Metadata": metadata,
    }
    with Stubber(s3_api) as stub:
        stub.add_client_error(
            "put_object",
            service_error_code="PreconditionFailed",
            http_status_code=412,
            expected_params=parameters,
        )
        stub.add_response(
            "get_object",
            {
                "ETag": _ETAG,
                "VersionId": "stable-artifact",
                "ContentLength": len(_CONTENT),
                "Metadata": metadata,
                "ContentType": request.media_type,
                "Body": StreamingBody(BytesIO(_CONTENT), len(_CONTENT)),
            },
            target,
        )
        stub.add_client_error(
            "put_object",
            service_error_code="PreconditionFailed",
            http_status_code=412,
            expected_params=parameters,
        )
        stub.add_response(
            "get_object",
            {
                "ETag": _ETAG,
                "VersionId": "stable-artifact",
                "ContentLength": len(_CONTENT),
                "Metadata": {},
                "ContentType": request.media_type,
                "Body": StreamingBody(BytesIO(_CONTENT), len(_CONTENT)),
            },
            target,
        )
        recovered = stored.put(request=request, chunks=[_CONTENT])
        assert recovered.content_hash == request.expected_hash
        assert recovered.provider_version == "version:stable-artifact"
        with pytest.raises(ArtifactConflictError):
            _ = stored.put(request=request, chunks=[_CONTENT])
        exact = {**target, "VersionId": "stable-artifact"}
        stub.add_response(
            "get_object",
            {
                "ETag": _ETAG,
                "VersionId": "different-version",
                "ContentLength": len(_CONTENT),
                "Metadata": metadata,
                "ContentType": request.media_type,
                "Body": StreamingBody(BytesIO(_CONTENT), len(_CONTENT)),
            },
            exact,
        )
        with pytest.raises(ArtifactConflictError):
            _ = stored.get(artifact=recovered, max_bytes=len(_CONTENT))
        stub.add_client_error(
            "get_object",
            service_error_code="NoSuchVersion",
            http_status_code=404,
            expected_params=exact,
        )
        assert not stored.verify(artifact=recovered)
        stub.assert_no_pending_responses()


async def test_s3_graph_read_requires_exact_manifest(*, s3_api: S3Client) -> None:
    from base64 import b64encode  # noqa: PLC0415 -- Provider contract fixture.

    from botocore.response import StreamingBody  # noqa: PLC0415 -- Optional S3 runtime.
    from botocore.stub import Stubber  # noqa: PLC0415 -- Optional S3 runtime.

    from domain_kernel import (  # noqa: PLC0415 -- Selected optional provider.
        ArtifactConflictError,
        ArtifactWriteRequest,
        Iri,
        ModelId,
        ModelScope,
        ModelVersion,
        RdfGraphRole,
        S3ArtifactStore,
        SemanticArtifactMetadata,
    )
    from domain_kernel.configuration import S3Store  # noqa: PLC0415
    from domain_kernel.shared.domain.codecs.record_codec import RecordCodec  # noqa: PLC0415

    project = ProjectId(value="recruitment")
    model = ModelId(value="current")
    digest = Hashing.hash_bytes(content=_CONTENT)
    graph = SemanticArtifactMetadata(
        model=ModelVersion(
            scope=ModelScope(project_id=project, model_id=model), version="1", content_hash=digest
        ),
        graph_iri=Iri(value="https://example.org/ontology"),
        role=RdfGraphRole.ONTOLOGY,
        mapping_version="dk-rdf/1.0",
        assessment_hash=digest,
        manifest=b'{"obligations":[]}',
    )
    request = ArtifactWriteRequest(
        project_id=project,
        model_id=model,
        store="graphs",
        key="projects/recruitment/v1/ontology.ttl",
        media_type="text/turtle",
        expected_hash=digest,
        semantic=graph,
    )
    store = S3ArtifactStore(
        config=S3Store(
            name="graphs", bucket="outputs-test", prefix="approved/", credentials=AwsDefaultChain()
        ),
        client=s3_api,
    )
    identity = Hashing.hash_bytes(
        content=RecordCodec.encode(value=request, root_type=ArtifactWriteRequest)
    )
    assert graph.manifest is not None
    objects = (
        (graph.manifest_filename, graph.manifest, "application/json", graph.manifest_hash),
        ("ontology.ttl", _CONTENT, request.media_type, identity),
    )
    with Stubber(s3_api) as stub:
        legacy = replace(graph, assessment_hash=None, manifest=None)
        with pytest.raises(ArtifactConflictError):
            _ = store.put(request=replace(request, semantic=legacy), chunks=(_CONTENT,))
        for name, data, media, marker in objects:
            checksum = b64encode(
                bytes.fromhex(Hashing.hash_bytes(content=data).value.removeprefix("sha256:"))
            ).decode()
            stub.add_response(
                "put_object",
                {"VersionId": "one", "ETag": _ETAG},
                {
                    "Bucket": "outputs-test",
                    "Key": f"approved/projects/recruitment/v1/{name}",
                    "Body": data,
                    "ContentLength": len(data),
                    "ContentType": media,
                    "IfNoneMatch": "*",
                    "ChecksumSHA256": checksum,
                    "Metadata": {"dk-request-hash": marker.value},
                },
            )
        artifact = store.put(request=request, chunks=(_CONTENT,))
        for corrupt in (True, False):
            for name, data, media, marker in reversed(objects):
                target = {
                    "Bucket": "outputs-test",
                    "Key": f"approved/projects/recruitment/v1/{name}",
                }
                if name == "ontology.ttl":
                    target["VersionId"] = "one"
                payload = b"{}" if corrupt and name == graph.manifest_filename else data
                stub.add_response(
                    "get_object",
                    {
                        "ETag": _ETAG,
                        "VersionId": "one",
                        "ContentLength": len(payload),
                        "ContentType": media,
                        "Body": StreamingBody(BytesIO(payload), len(payload)),
                        "Metadata": {"dk-request-hash": marker.value},
                    },
                    target,
                )
            if corrupt:
                with pytest.raises(ArtifactConflictError):
                    _ = store.get(artifact=artifact, max_bytes=len(_CONTENT))
            else:
                assert store.get(artifact=artifact, max_bytes=len(_CONTENT)) == _CONTENT
        stub.assert_no_pending_responses()


def _configured_sharepoint() -> SharePointReader:
    return SharePointReader(
        name="docs",
        drive_id="drive",
        root_item_id="approved",
        credentials=EntraClientSecret(
            tenant_id="tenant", client_id="client", client_secret=Env(env="GRAPH_TEST_SECRET")
        ),
    )


async def test_configured_sharepoint_metadata_limit_is_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cap = 2 * 1024 * 1024
    path = "reader.sharepoint.max_metadata_bytes"
    monkeypatch.setenv("GRAPH_TEST_SECRET", "local-fixture")
    configured = dk.Client(
        config=dk.ClientConfiguration(base_dir=tmp_path, readers=[_configured_sharepoint()])
    )
    record = configured.inspect_configuration().limits[path]
    assert record.origin is dk.LimitOrigin.READER
    assert record.effective == cap
    project = await configured.create_project(name="orders")
    file = dk.Document(
        kind=dk.DocumentFormat.MD, location=ReaderLocation(reader="docs", path="order.md")
    )
    applicable = project.inspect_document_limits(document=file)[path]
    assert applicable == replace(record, operation="ingest_document")


@pytest.mark.usefixtures("no_document_dispatch")
@pytest.mark.parametrize("declared", [True, False])
async def test_graph_metadata_limit_uses_distinct_bytes_and_typed_guidance(
    tmp_path: Path, *, declared: bool
) -> None:
    if find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    import httpx  # noqa: PLC0415 - Optional provider fixture.

    cap = 2 * 1024 * 1024
    path = "reader.sharepoint.max_metadata_bytes"
    calls: list[int] = []
    requested = cap - 1

    def serve(request: Request) -> Response:
        assert request.url.host == "graph.microsoft.com"
        raw = b'{"value":[]}'.ljust(requested)
        calls.append(len(raw))
        if declared:
            return httpx.Response(200, content=raw)
        return httpx.Response(200, stream=httpx.ByteStream(raw))

    settings = _configured_sharepoint()
    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as remote:
        reader = dk.SharePointReaderAdapter(config=settings, credentials=_Token(), client=remote)
        client = dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                processing=dk.InMemoryProcessing(max_source_bytes=8),
                readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            ),
            integrations=dk.ClientIntegrations(
                source_readers={"docs": reader}, format_parsers={"document": TextParser()}
            ),
        )
        project = await client.create_project(name="orders")
        descriptor = dk.Document(
            kind=dk.DocumentFormat.MD, location=dk.ReaderLocation(reader="docs", path="report.md")
        )
        selection = dk.SourceFolder(location=dk.ReaderLocation(reader="docs", path="."))
        inspected = project.inspect_document_limits(document=descriptor)
        assert inspected[path].origin is dk.LimitOrigin.READER
        local = dk.Document(kind=dk.DocumentFormat.MD, path="note.md")
        assert all(item.path != path for item in project.inspect_document_limits(document=local))
        assert not calls
        for requested in (cap - 1, cap):
            assert not (await project.ingest_documents(folder=selection)).failures
            assert calls[-1] == requested
        requested = cap + 1
        (failure,) = (await project.ingest_documents(folder=selection)).failures
        with pytest.raises(dk.ResourceLimitError) as refused:
            _ = await project.ingest_document(document=descriptor)
        assert calls == [cap - 1, cap, cap + 1, cap + 1]
        assert refused.value.limit is not None
        assert refused.value.limit == inspected[path]
        assert client.inspect_configuration().limits[path].effective == cap
        assert failure.limit is not None
        for error in (failure, refused.value):
            limit = error.limit
            assert limit is not None
            assert limit.path == path
            assert limit.unit == "bytes"
            assert limit.effective == cap
            assert error.observed == cap + 1
            assert "metadata" in limit.next_action.lower()
        assert "report.md" not in str(refused.value)
        assert not (await project.list_sources()).items
        (tmp_path / "inputs").mkdir()
        _ = (tmp_path / "inputs/note.md").write_text("Order")
        result = await project.ingest_document(document=local)
        assert result.intake is not None
        assert all(item.path != path for item in result.intake.limits)
        assert calls == [cap - 1, cap, cap + 1, cap + 1]


@pytest.mark.parametrize("provider", ["s3", "graph"])
async def test_repeated_cancellation_waits_for_blocking_reader(
    provider: str, caplog: pytest.LogCaptureFixture
) -> None:
    if provider == "graph" and find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    entered = Event()
    release = Event()
    finished = Event()

    def hold() -> SecretStr:
        entered.set()
        try:
            assert release.wait(timeout=15)
            raise SourceReadError(message="The local provider stopped.")
        finally:
            finished.set()

    class HeldProvider:
        def get_token(self, *, scope: str) -> SecretStr:
            assert scope == "https://graph.microsoft.com/.default"
            return hold()

    async def perform() -> None:
        if provider == "s3":
            _ = await run_s3_request(call=hold)
            return
        import httpx  # noqa: PLC0415 - Optional provider fixture.

        config = SharePointReader(
            name="evidence",
            drive_id="drive",
            root_item_id="approved",
            credentials=EntraClientSecret(
                tenant_id="tenant", client_id="client", client_secret=Env(env="GRAPH_TEST_SECRET")
            ),
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(400))
        ) as client:
            reader = dk.SharePointReaderAdapter(
                config=config, credentials=HeldProvider(), client=client
            )
            _ = await reader.list_children(
                location=ReaderLocation(reader="evidence", path="."), limits=SourceSelectionLimits()
            )

    task = asyncio.create_task(perform())
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        for _attempt in range(3):
            _ = task.cancel()
            await asyncio.sleep(0)
        departed = task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not departed
    assert finished.is_set()
    await asyncio.sleep(0)
    assert "exception in shielded future" not in caplog.text


def _remote_host(*, root: Path, name: str, reader: dk.SourceReader, maximum: int = 3) -> dk.Client:
    return dk.Client(
        config=dk.ClientConfiguration(
            base_dir=root,
            inference=dk.InferencePolicy(offline=True),
            source_selection=SourceSelectionLimits(max_listing_entries=maximum),
        ),
        integrations=dk.ClientIntegrations(
            source_readers={name: reader}, format_parsers={"document": TextParser()}
        ),
    )


async def _guarded_folder(
    *, root: Path, name: str, reader: dk.SourceReader, recover: bool
) -> tuple[dk.Project, dk.Evidence]:
    folder = dk.SourceFolder(
        location=ReaderLocation(reader=name, path="."),
        idempotency_key="saved-listing",
        retain_original=dk.CopyTo(store="artifacts") if recover else None,
    )
    initial = await _remote_host(root=root, name=name, reader=reader).create_project(name="orders")
    first = await initial.ingest_documents(folder=folder)
    (refusal,) = first.failures
    assert refusal.code == "source_revision_mismatch"
    assert isinstance(refusal.input, dk.SourceInput)
    assert not (await initial.list_sources()).items

    async def reopen() -> dk.Project:
        return await _remote_host(root=root, name=name, reader=reader).get_project(name="orders")

    if recover:

        async def interrupt(*_args: object, **_kwargs: object) -> None:
            raise dk.SourceReadError(message="Receipt write interrupted.", retryable=True)

        writing = await reopen()
        with pytest.MonkeyPatch.context() as injection:
            injection.setattr(SQLiteSources, "add_result", interrupt)
            stopped = await writing.ingest_documents(documents=[refusal.input])
        (attempt,) = stopped.failures
        assert attempt.code == "source_read"
        assert attempt.retryable
        assert not (await writing.list_sources()).items

    host = await reopen()
    subset = await host.ingest_documents(documents=[refusal.input])
    assert not subset.failures, [(f.code, f.message) for f in subset.failures]
    (outcome,) = subset.successes
    receipt = outcome.ingested_source
    assert receipt.revision_id.value == Hashing.hash_bytes(content=_CONTENT).value
    assert receipt.evidence
    assert (receipt.retained_original is not None) == recover
    replay = await reopen()
    assert await replay.ingest_documents(folder=folder) == subset
    assert await replay.ingest_documents(documents=[refusal.input]) == subset
    (citation,) = receipt.evidence
    assert citation.source == receipt.revision
    return replay, citation


@pytest.mark.usefixtures("no_document_dispatch")
@pytest.mark.parametrize("version", [None, "first-version"])
@pytest.mark.parametrize("recover", [False, True])
async def test_s3_preserves_listing_guard_and_acquired_revision(
    tmp_path: Path, s3_api: S3Client, s3_config: S3Reader, version: str | None, *, recover: bool
) -> None:
    from botocore.response import StreamingBody  # noqa: PLC0415 - Optional provider fixture.
    from botocore.stub import Stubber  # noqa: PLC0415 - Optional provider fixture.

    target = {"Bucket": "sources-test", "Key": "manuals/order.md"}
    listing = {"Bucket": "sources-test", "Prefix": "manuals/", "Delimiter": "/", "MaxKeys": 3}
    pin = {} if version is None else {"VersionId": version}
    attrs = {"ContentLength": len(_CONTENT), "ETag": _ETAG, **pin}
    with Stubber(s3_api) as stub:
        stub.add_response(
            "list_objects_v2",
            {
                "IsTruncated": False,
                "Contents": [{"Key": target["Key"], "ETag": _ETAG, "Size": len(_CONTENT)}],
            },
            listing,
        )
        stub.add_response("head_object", {**attrs, "ETag": '"other"'}, target)
        stub.add_response("head_object", attrs, target)
        stub.add_response(
            "get_object",
            {**attrs, "Body": StreamingBody(BytesIO(_CONTENT), len(_CONTENT))},
            {**target, **pin, "IfMatch": _ETAG},
        )
        replay, citation = await _guarded_folder(
            root=tmp_path,
            name="inputs",
            reader=dk.S3ReaderAdapter(config=s3_config, client=s3_api),
            recover=recover,
        )
        origin = citation.source.origin
        assert isinstance(origin, dk.FileOrigin)
        assert origin.provider_version == (
            "etag:" + _ETAG if version is None else "version:" + version
        )
        assert origin.listing_version == (None if version is None else "etag:" + _ETAG)
        stub.assert_no_pending_responses()
        if recover:
            stub.add_client_error(
                "head_object",
                service_error_code="NoSuchKey",
                http_status_code=404,
                expected_params={**target, **pin},
            )
        else:
            stub.add_response("head_object", attrs, {**target, **pin})
            stub.add_response(
                "get_object",
                {**attrs, "Body": StreamingBody(BytesIO(_CONTENT), len(_CONTENT))},
                {**target, **pin, "IfMatch": _ETAG},
            )
        exact = await replay.get_evidence(evidence=citation)
        assert exact.excerpt == _CONTENT.decode()
        stub.assert_no_pending_responses()


@pytest.mark.usefixtures("no_document_dispatch")
@pytest.mark.parametrize("recover", [False, True])
async def test_graph_preserves_listing_guard_and_acquired_revision(
    tmp_path: Path, *, recover: bool
) -> None:
    if find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    import httpx  # noqa: PLC0415 - Optional provider fixture.

    listed = downloads = resolutions = 0
    updated = False
    item = {
        "id": "record",
        "name": "order.md",
        "eTag": _ETAG,
        "size": len(_CONTENT),
        "file": {"mimeType": "text/markdown"},
        "webUrl": "https://publisher.sharepoint.com/sites/example/order.md",
        "parentReference": {"driveId": "drive", "id": "approved"},
    }

    def respond(request: Request) -> Response:
        nonlocal listed, downloads, resolutions
        resource = request.url.path
        if resource.endswith("/items/approved/children"):
            listed += 1
            return httpx.Response(200, json={"value": [item]})
        if resource.endswith("/items/approved:/order.md"):
            resolutions += 1
            return httpx.Response(
                200, json={**item, "eTag": '"changed"'} if resolutions == 1 or updated else item
            )
        if resource.endswith("/items/record/versions"):
            return httpx.Response(200, json={"value": [{"id": "4.0" if updated else "3.0"}]})
        route = "/items/record/versions/3.0/content" if updated else "/items/record/content"
        assert resource.endswith(route)
        downloads += 1
        return httpx.Response(200, content=_CONTENT)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as remote:
        reader = dk.SharePointReaderAdapter(
            config=_configured_sharepoint(), credentials=_Token(), client=remote
        )
        replay, citation = await _guarded_folder(
            root=tmp_path, name="docs", reader=reader, recover=recover
        )
        origin = citation.source.origin
        assert isinstance(origin, dk.FileOrigin)
        assert origin.provider_version is not None
        assert origin.listing_version == _ETAG
        assert '"version_id":"3.0"' in origin.provider_version
        assert (listed, downloads, resolutions) == (1, 1, 3)
        updated = True
        exact = await replay.get_evidence(evidence=citation)
        assert exact.excerpt == _CONTENT.decode()
        assert (listed, downloads, resolutions) == (1, 2, 4)


@pytest.mark.usefixtures("no_document_dispatch")
@pytest.mark.parametrize(("first", "total"), [(1, 2), (1, 3), (1, 4), (3, 6)])
async def test_s3_request_never_exceeds_remaining_entries_or_one_probe(
    tmp_path: Path, s3_api: S3Client, s3_config: S3Reader, first: int, total: int
) -> None:
    from botocore.stub import Stubber  # noqa: PLC0415 - Optional provider fixture.

    maximum = 3
    client = _remote_host(
        root=tmp_path,
        name="inputs",
        reader=dk.S3ReaderAdapter(config=s3_config, client=s3_api),
        maximum=maximum,
    )
    project = await client.create_project(name="orders")
    folder = dk.SourceFolder(
        location=ReaderLocation(reader="inputs", path="."), exclude=["**/*.txt"]
    )
    with Stubber(s3_api) as stub:
        visited = 0
        while visited < total and visited <= maximum:
            allowance = max(1, maximum - visited)
            until = first if visited == 0 else min(visited + allowance, total)
            params = {
                "Bucket": "sources-test",
                "Prefix": "manuals/",
                "Delimiter": "/",
                "MaxKeys": allowance,
            }
            if visited:
                params["ContinuationToken"] = str(visited)
            response = {
                "IsTruncated": until < total,
                **({"NextContinuationToken": str(until)} if until < total else {}),
                "Contents": [
                    {"Key": f"manuals/{i}.txt", "ETag": _ETAG} for i in range(visited, until)
                ],
            }
            stub.add_response("list_objects_v2", response, params)
            visited = until
        result = await project.ingest_documents(folder=folder)
        stub.assert_no_pending_responses()
    if total <= maximum:
        assert not result.items
    else:
        (failure,) = result.failures
        assert failure.limit is not None
        assert failure.limit.path == "source_selection.max_listing_entries"
        assert failure.observed == maximum + 1
    assert not (await project.list_sources()).items


@pytest.mark.usefixtures("no_document_dispatch")
@pytest.mark.parametrize(("first", "count"), [(1, 2), (1, 3), (1, 4), (3, 3), (3, 4), (3, 6)])
async def test_graph_caps_mapped_children_across_opaque_continuations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: int, count: int
) -> None:
    if find_spec("httpx") is None:
        pytest.skip("Install the sharepoint extra.")
    import httpx  # noqa: PLC0415 - Optional provider fixture.

    maximum = 3
    visible: list[str] = []
    keys: list[bytes] = []

    def respond(request: Request) -> Response:
        keys.append(request.url.query)
        route = "/v1.0/drives/drive/items/approved/children"
        assert request.url.path == route
        if len(keys) == 1:
            assert request.url.params["$top"] == str(maximum)
        else:
            assert request.url.query == b"opaque=next"
        start = 0 if len(keys) == 1 else first
        stop = first if start == 0 else count
        items = [
            {
                "name": f"item-{number}.txt",
                "id": f"entry-{number}",
                "eTag": _ETAG,
                "size": 1,
                "file": {"mimeType": "text/plain"},
                "parentReference": {"driveId": "drive", "id": "approved"},
            }
            for number in range(start, stop)
        ]
        if start == 0:
            return httpx.Response(
                200,
                json={
                    "value": items,
                    "@odata.nextLink": "https://graph.microsoft.com" + route + "?opaque=next",
                },
            )
        return httpx.Response(200, json={"value": items})

    convert = dk.SourceEntry.__post_init__

    def observe(entry: dk.SourceEntry) -> None:
        visible.append(entry.location.path)
        convert(entry)

    monkeypatch.setattr(dk.SourceEntry, "__post_init__", observe)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as remote:
        reader = dk.SharePointReaderAdapter(
            config=_configured_sharepoint(), credentials=_Token(), client=remote
        )
        project = await _remote_host(
            root=tmp_path, name="docs", reader=reader, maximum=maximum
        ).create_project(name="orders")
        result = await project.ingest_documents(
            folder=dk.SourceFolder(
                location=ReaderLocation(reader="docs", path="."), exclude=["**/*.txt"]
            )
        )
    if count <= maximum:
        assert not result.items
    else:
        (failure,) = result.failures
        assert failure.limit is not None
        assert failure.limit.path == "source_selection.max_listing_entries"
        assert failure.observed == maximum + 1
    assert keys[1:] == [b"opaque=next"]
    assert len(visible) <= maximum + 1
    assert not (await project.list_sources()).items
