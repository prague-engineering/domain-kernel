"""Optional HTTPX adapter. Imported only for explicitly authorized handoffs."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, final, override

import httpx2 as httpx

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.infrastructure.litellm.completion import _Completion
from domain_kernel.discovery.infrastructure.mappers.lite_llm_response_mapper import (
    LiteLLMResponseMapper,
)
from domain_kernel.discovery.infrastructure.mappers.receipt_mapper import ReceiptMapper
from domain_kernel.discovery.infrastructure.response_body import ResponseBody

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.infrastructure.litellm.call import _Call
    from domain_kernel.discovery.infrastructure.litellm.completion_transport import (
        CompletionTransport,
    )
    from domain_kernel.discovery.infrastructure.release_boundary import ReleaseBoundary


@final
class BoundTransport(httpx.AsyncBaseTransport):
    """Discard vendor routing, mutable request state and automatic redirect behavior."""

    def __init__(self, *, release: ReleaseBoundary, api_key: str, request_id: str) -> None:
        """Create one isolated transport for one checked body."""
        self.release = release
        self._api_key = api_key
        self._request_id = request_id
        self._provider: _Completion | None = None
        self._transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False, http2=False)

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Match vendor final fields then build a private HTTP request from the frozen pair."""
        release = self.release
        if request.method != "POST" or release.released:
            raise DispatchDeniedError(message="Disable redirects, retries and alternative routes.")
        release.handoff.verify(url=str(request.url), content=request.content)
        outbound = httpx.Request(
            "POST",
            release.handoff.destination.url,
            content=release.handoff.content,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "X-Client-Request-Id": self._request_id,
            },
            extensions={"trace": release.trace, "timeout": request.extensions.get("timeout", {})},
        )
        if outbound.content != release.handoff.content:
            raise DispatchDeniedError(message="Restore the authorized payload.")
        release.handoff.verify(url=str(outbound.url), content=outbound.content)
        try:
            response = await self._transport.handle_async_request(outbound)
            response = await self._observe(response)
        except httpx.TimeoutException:
            if release.recorder is not None:
                await release.recorder.failed(error=TimeoutError())
            raise
        if response.status_code != int(httpx.codes.OK):
            await response.aclose()
            raise DispatchUncertainError(
                message=(
                    "The receiver returned a non-success status. Check delivery "
                    "before any new request."
                )
            )
        return response

    async def _observe(self, response: httpx.Response) -> httpx.Response:
        """Observe the decoded entity before vendor status handling can discard its usage."""
        recorder = self.release.recorder
        measured = ResponseBody(maximum=self.release.maximum_response_bytes)
        try:
            try:
                body = await measured.read(
                    encoding=response.headers.get("content-encoding", "").strip().lower(),
                    chunks=response.aiter_raw(),
                )
            finally:
                await response.aclose()
        except BaseException as error:
            if recorder is not None and recorder.attempt is not None:
                observed = replace(
                    recorder.attempt,
                    received_bytes=measured.received,
                    envelope_size="at_least",
                    envelope_bytes=measured.expanded,
                )
                if isinstance(error, DispatchUncertainError):
                    observed = replace(
                        observed,
                        outcome="oversize" if measured.overflow else "invalid",
                        diagnostic=str(measured.refusal()),
                    )
                await recorder.observe(observed, finish=True)
            raise
        if recorder is not None:
            await self._receipt(
                response=response, body=body, received=measured.received, recorder=recorder
            )
        # Reconstruct the decoded entity once. Never ask the vendor to decompress it again.
        headers = [
            (key, value)
            for key, value in response.headers.multi_items()
            if key not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        return httpx.Response(
            response.status_code, headers=headers, content=body, extensions=response.extensions
        )

    async def _receipt(
        self, *, response: httpx.Response, body: bytes, received: int, recorder: RequestRecorder
    ) -> None:
        """Save measured transport bounds and cleanup without retaining excess bytes."""
        observed = ReceiptMapper.completion(
            recorder=recorder,
            body=body,
            credential=self._api_key,
            success=response.status_code == int(httpx.codes.OK),
        )
        observed = replace(observed, received_bytes=received, received_complete=True)
        if response.status_code in (httpx.codes.REQUEST_TIMEOUT, httpx.codes.GATEWAY_TIMEOUT):
            observed = replace(observed, outcome="timeout")
        if ReceiptMapper.echo(body=body, credential=self._api_key) or any(
            self._api_key in value for value in response.headers.values()
        ):
            await recorder.observe(replace(observed, outcome="invalid"), finish=True)
            raise DispatchUncertainError(
                message="The receiver returned restricted metadata. Inspect delivery."
            )
        await recorder.observe(observed, finish=True)

    @override
    async def aclose(self) -> None:
        """Close the one-use pool even on cancellation."""
        await self._transport.aclose()

    async def _check_completion(self, response: httpx.Response) -> None:
        """Reject unknown stop reasons before LiteLLM can log or normalize them."""
        completion = _Completion.model_validate_json(await response.aread())
        if len(completion.choices) != 1 or completion.choices[0].finish_reason not in (
            "stop",
            "length",
        ):
            raise DispatchUncertainError(
                message="Check the provider completion before repeating this request."
            )

        self._provider = completion

    @staticmethod
    async def vendor_completion(
        *, transport: CompletionTransport, release: ReleaseBoundary, call: _Call
    ) -> object:
        """Pin the vendor to a single OpenAI client with no ambient routes."""
        from openai import AsyncOpenAI  # noqa: PLC0415

        boundary = BoundTransport(
            release=release,
            api_key=call["api_key"],
            request_id=call["extra_headers"]["X-Client-Request-Id"],
        )
        async with httpx.AsyncClient(
            transport=boundary,
            timeout=call["timeout"],
            trust_env=False,
            follow_redirects=False,
            event_hooks={"response": [boundary._check_completion]},
        ) as http:
            call["client"] = AsyncOpenAI(
                api_key=call["api_key"],
                base_url=call["api_base"],
                max_retries=0,
                timeout=call["timeout"],
                http_client=http,
            )
            call["custom_llm_provider"] = "openai"
            raw = await transport(**call)
            if not release.released:
                # Discard a bypassed completion. The gateway rejects it as a pre-dispatch denial.
                return None
            provider = boundary._provider
            if provider is None:
                raise DispatchUncertainError(message="Verify the original provider response.")
            # The vendor normalizes content but also synthesizes IDs and zero usage.
            # Only the validated response at this one-use boundary owns those facts.
            return LiteLLMResponseMapper.parse(raw=raw).model_copy(
                update={"id": provider.id, "model": provider.model, "usage": provider.usage}
            )

    @staticmethod
    async def send(
        *, release: ReleaseBoundary, api_key: str, timeout_seconds: float | None, request_id: str
    ) -> tuple[object, str | None]:
        """Use the same verified handoff for a company gateway and classifier."""
        transport = BoundTransport(release=release, api_key=api_key, request_id=request_id)
        async with httpx.AsyncClient(
            transport=transport, timeout=timeout_seconds, trust_env=False, follow_redirects=False
        ) as client:
            response = await client.post(
                release.handoff.destination.url, content=release.handoff.content
            )
            return response.json(), response.headers.get("x-request-id")
