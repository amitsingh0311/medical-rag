"""Contract tests for OpenRouter embedding requests and safe failures."""

import json

import httpx
import pytest
from pydantic import SecretStr

from app.documents.processing import DocumentProcessingError, OpenRouterEmbeddingAdapter


def make_adapter(handler, *, dimensions: int = 2, batch_size: int = 128):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = OpenRouterEmbeddingAdapter(
        model_name="nvidia/nemotron-3.5-embed-1b:free",
        revision="20261021",
        api_key=SecretStr("test-secret-token"),
        base_url="https://openrouter.example/api/v1",
        dimensions=dimensions,
        batch_size=batch_size,
        min_request_interval_seconds=0,
        client=client,
    )
    return adapter, client


def test_openrouter_batches_inputs_and_restores_response_order() -> None:
    requests: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        assert request.headers["authorization"] == "Bearer test-secret-token"
        count = len(body["input"])
        return httpx.Response(
            200,
            json={
                "model": "nvidia/nemotron-3.5-embed-1b:free",
                "data": [
                    {"index": index, "embedding": [float(index + 1), 0.0]}
                    for index in reversed(range(count))
                ],
            },
        )

    adapter, client = make_adapter(respond, batch_size=2)
    try:
        vectors = adapter.embed(["one", "two", "three"], input_type="query")
    finally:
        client.close()

    assert vectors == [[1.0, 0.0], [2.0, 0.0], [1.0, 0.0]]
    assert [len(request["input"]) for request in requests] == [2, 1]
    assert all(request["input_type"] == "query" for request in requests)
    assert all(request["dimensions"] == 2 for request in requests)


@pytest.mark.parametrize(
    "data,code",
    [
        ([{"index": 0, "embedding": [1.0]}], "embedding_invalid_dimensions"),
        ([{"index": 1, "embedding": [1.0, 0.0]}], "embedding_invalid_output"),
        ([{"index": 0, "embedding": [float("nan"), 0.0]}], "embedding_invalid_output"),
    ],
)
def test_openrouter_rejects_invalid_vector_responses(data, code: str) -> None:
    response_body = json.dumps({"data": data}, allow_nan=True).encode()
    adapter, client = make_adapter(lambda _request: httpx.Response(200, content=response_body))
    try:
        with pytest.raises(DocumentProcessingError) as error:
            adapter.embed(["public test text"])
    finally:
        client.close()
    assert error.value.code == code


def test_openrouter_maps_rate_limits_to_a_safe_error_code() -> None:
    adapter, client = make_adapter(lambda _request: httpx.Response(429, text="private details"))
    try:
        with pytest.raises(DocumentProcessingError) as error:
            adapter.embed(["public test text"])
    finally:
        client.close()
    assert error.value.code == "embedding_rate_limited"
    assert "private details" not in str(error.value)


def test_openrouter_adapter_redacts_api_key_from_repr() -> None:
    adapter, client = make_adapter(lambda _request: httpx.Response(200, json={"data": []}))
    try:
        assert "test-secret-token" not in repr(adapter)
    finally:
        client.close()


def test_openrouter_requires_an_api_key_before_sending_requests() -> None:
    adapter, client = make_adapter(lambda _request: pytest.fail("must not make a request"))
    adapter.api_key = None
    try:
        with pytest.raises(DocumentProcessingError) as error:
            adapter.embed(["public test text"])
    finally:
        client.close()
    assert error.value.code == "embedding_provider_not_configured"


@pytest.mark.parametrize("kind", ["query", "passage"])
def test_safety_checks_entire_embedding_input_before_any_http(kind: str) -> None:
    adapter, client = make_adapter(
        lambda _request: pytest.fail("unexpected provider call"), batch_size=1
    )
    try:
        with pytest.raises(DocumentProcessingError, match="content_safety_blocked"):
            adapter.embed(["First safe example", "Patient ID: synthetic"], input_type=kind)
    finally:
        client.close()
