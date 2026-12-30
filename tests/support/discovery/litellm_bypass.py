"""Verify the mocked LiteLLM denial in a fresh interpreter with no network access."""

import asyncio
import socket
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

import domain_kernel as dk
from tests.support.discovery.make_request import make_request
from tests.support.inference import synthetic_access


async def _check(*, directory: Path) -> None:
    target = dk.InferenceDestination(
        url="http://127.0.0.1:8080/v1/chat/completions", deployment="openai/freight"
    )
    gateway = dk.LiteLLMGateway(
        api_base="http://127.0.0.1:8080/v1",
        model=target.deployment,
        api_key="fixture",
        access=replace(synthetic_access(destination=target), state_directory=directory),
    )
    request = make_request(name="doc", text="Freight.", scope="Scope", arm="checked")
    completion = AsyncMock(return_value={"choices": [{"message": {"content": "{}"}}]})
    with (
        patch.object(
            socket.socket, "connect", side_effect=AssertionError("Unexpected connection")
        ) as connect,
        patch("litellm.acompletion", completion),
        pytest.raises(dk.DispatchDeniedError, match="Select a verifiable LiteLLM transport"),
    ):
        _ = await gateway.generate(request=request)
    completion.assert_awaited_once()
    connect.assert_not_called()


if __name__ == "__main__":
    asyncio.run(_check(directory=Path(sys.argv[1])))
    _ = sys.stdout.write("denied without a connection\n")
