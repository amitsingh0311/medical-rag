"""Tests for strict, secret-safe OpenRouter chat completion handling."""

import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.rag.generation import (
    GenerationUnavailable,
    OpenRouterChatAdapter,
)


def test_chat_adapter_sends_structured_request_and_validates_model_output() -> None:
    citation_id = uuid4()
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers["authorization"]
        sent = json.loads(request.content)
        seen["model"] = sent["model"]
        seen["response_format"] = sent["response_format"]
        return httpx.Response(
            200,
            json={
                "model": "provider/resolved-model",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "answer": "The synthetic reference says this.",
                                    "citation_chunk_ids": [str(citation_id)],
                                    "limitations": [],
                                }
                            )
                        }
                    }
                ],
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = OpenRouterChatAdapter(
        api_key=SecretStr("private-test-key"),
        base_url="https://openrouter.example/api/v1",
        model="openrouter/free",
        client=client,
    )

    async def run():
        try:
            output = await adapter.generate(
                question="What does the source say?",
                locale="en",
                evidence=[{"chunk_id": str(citation_id), "text": "Synthetic source."}],
            )
            return output
        finally:
            await client.aclose()

    output = asyncio.run(run())
    assert output.citation_chunk_ids == [citation_id]
    assert seen["authorization"] == "Bearer private-test-key"
    assert seen["model"] == "openrouter/free"
    assert seen["response_format"]["type"] == "json_schema"  # type: ignore[index]
    assert adapter.resolved_model == "provider/resolved-model"
    assert "private-test-key" not in repr(adapter)


@pytest.mark.parametrize(
    ("status_code", "code"),
    [(429, "generation_rate_limited"), (502, "generation_provider_error")],
)
def test_chat_adapter_maps_provider_status_to_safe_errors(status_code: int, code: str) -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(status_code, text="do not expose provider details")
        )
    )
    adapter = OpenRouterChatAdapter(
        api_key=SecretStr("private-test-key"),
        base_url="https://openrouter.example/api/v1",
        model="openrouter/free",
        client=client,
    )

    async def run():
        try:
            await adapter.generate(question="q", locale="en", evidence=[])
        finally:
            await client.aclose()

    with pytest.raises(GenerationUnavailable, match=code) as error:
        asyncio.run(run())
    assert "do not expose" not in str(error.value)


def test_chat_adapter_rejects_malformed_structured_output() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
        )
    )
    adapter = OpenRouterChatAdapter(
        api_key=SecretStr("private-test-key"),
        base_url="https://openrouter.example/api/v1",
        model="openrouter/free",
        client=client,
    )

    async def run():
        try:
            await adapter.generate(question="q", locale="en", evidence=[])
        finally:
            await client.aclose()

    with pytest.raises(GenerationUnavailable, match="generation_invalid_output"):
        asyncio.run(run())
