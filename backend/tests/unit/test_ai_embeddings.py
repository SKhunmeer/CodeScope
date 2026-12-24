"""Unit tests for the OpenAI-compatible embedding provider (Task 11)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from codescope.ai.embeddings import (
    OpenAICompatibleEmbeddingProvider,
    build_embedding_provider,
)
from codescope.ai.providers import (
    AIProviderConfigError,
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
)


def _make_transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _embedding_response(texts: list[str], *, dims: int = 4, indices: list[int] | None = None) -> httpx.Response:
    data = [
        {"index": pos if indices is None else indices[pos], "embedding": [0.1 * (pos + 1)] * dims}
        for pos in range(len(texts))
    ]
    return httpx.Response(200, json={"data": data})


async def test_embed_texts_batches_and_preserves_order() -> None:
    seen: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/embeddings")
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["model"] == "text-embedding-3-small"
        assert body["dimensions"] == 4
        texts = body["input"]
        seen.append(texts)
        # Deliberately return items out of order with explicit index fields.
        data = [
            {"index": pos, "embedding": [float(pos + 1)] * 4}
            for pos in reversed(range(len(texts)))
        ]
        return httpx.Response(200, json={"data": data})

    provider = OpenAICompatibleEmbeddingProvider(
        api_key="test-key",
        base_url="https://embeddings.example/v1",
        model_name="text-embedding-3-small",
        dimensions=4,
        batch_size=2,
        transport=_make_transport(handler),
    )
    try:
        vectors = await provider.embed_texts(["a", "b", "c"])
        assert seen == [["a", "b"], ["c"]]
        assert vectors == [[1.0] * 4, [2.0] * 4, [1.0] * 4]
    finally:
        await provider.aclose()


async def test_embed_texts_empty_input_makes_no_requests() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("unexpected HTTP request")

    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        transport=_make_transport(handler),
    )
    try:
        assert await provider.embed_texts([]) == []
    finally:
        await provider.aclose()


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, AIProviderPermanentError),
        (403, AIProviderPermanentError),
        (400, AIProviderPermanentError),
        (404, AIProviderPermanentError),
        (422, AIProviderPermanentError),
        (429, AIProviderRateLimitError),
        (500, AIProviderTransientError),
        (503, AIProviderTransientError),
    ],
)
async def test_status_mapping(status: int, expected: type[Exception]) -> None:
    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        max_retries=0,
        transport=_make_transport(lambda request: httpx.Response(status, json={})),
    )
    try:
        with pytest.raises(expected):
            await provider.embed_texts(["hello"])
    finally:
        await provider.aclose()


async def test_rate_limit_retry_after_is_preserved() -> None:
    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        transport=_make_transport(
            lambda request: httpx.Response(429, headers={"retry-after": "12"}, json={})
        ),
    )
    try:
        with pytest.raises(AIProviderRateLimitError) as exc_info:
            await provider.embed_texts(["hello"])
        assert exc_info.value.retry_after_seconds == 12.0
    finally:
        await provider.aclose()


async def test_transient_failures_retry_then_succeed() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(502, json={})
        return _embedding_response(["hello"])

    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        max_retries=2, transport=_make_transport(handler), sleep=fake_sleep,
    )
    try:
        vectors = await provider.embed_texts(["hello"])
        assert calls == 2
        assert len(slept) == 1
        assert vectors == [[0.1] * 4]
    finally:
        await provider.aclose()


async def test_timeout_retries_and_raises_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        max_retries=1, transport=_make_transport(handler),
    )
    try:
        with pytest.raises(AIProviderTransientError):
            await provider.embed_texts(["hello"])
    finally:
        await provider.aclose()


@pytest.mark.parametrize(
    "payload",
    [
        {"data": []},
        {"data": [{"index": 0, "embedding": [0.1, 0.2]}]},  # wrong dimension
        {"data": [{"index": 9, "embedding": [0.1] * 4}]},  # bad index
        {"data": [{"index": 0, "embedding": [float("nan")] * 4}]},  # non-finite (json null?)
        {"data": [{"index": 0, "embedding": ["x"] * 4}]},  # non-numeric
        "not a dict",
    ],
)
async def test_invalid_response_is_rejected(payload: object) -> None:
    body = json.dumps(payload)
    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        max_retries=0,
        transport=_make_transport(lambda request: httpx.Response(200, content=body)),
    )
    try:
        with pytest.raises(AIProviderTransientError):
            await provider.embed_texts(["hello"])
    finally:
        await provider.aclose()


async def test_invalid_json_is_transient() -> None:
    provider = OpenAICompatibleEmbeddingProvider(
        api_key="k", base_url="https://e.example", model_name="m", dimensions=4,
        max_retries=0,
        transport=_make_transport(lambda request: httpx.Response(200, content=b"not-json")),
    )
    try:
        with pytest.raises(AIProviderTransientError):
            await provider.embed_texts(["hello"])
    finally:
        await provider.aclose()


def test_build_embedding_provider_validation() -> None:
    with pytest.raises(AIProviderConfigError, match="RAG is not enabled"):
        build_embedding_provider(SimpleNamespace(rag_enabled=False))

    base = SimpleNamespace(
        rag_enabled=True,
        ai_embedding_provider="openai",
        ai_embedding_model="text-embedding-3-small",
        ai_embedding_dimensions=1536,
        ai_embedding_api_key=None,
        ai_api_key="fallback-key",
        ai_embedding_base_url=None,
        ai_provider="openai",
        ai_api_base_url="https://api.example/v1",
        ai_embedding_batch_size=64,
        ai_timeout_seconds=60.0,
        ai_max_retries=2,
    )
    provider = build_embedding_provider(base)
    assert provider.model_name == "text-embedding-3-small"
    assert provider.dimensions == 1536
    assert provider._client.base_url.host == "api.example"  # noqa: SLF001

    missing_key = SimpleNamespace(**{**vars(base), "ai_api_key": None})
    with pytest.raises(AIProviderConfigError, match="API key"):
        build_embedding_provider(missing_key)

    bad_provider = SimpleNamespace(**{**vars(base), "ai_embedding_provider": "cohere"})
    with pytest.raises(AIProviderConfigError, match="Unknown embedding provider"):
        build_embedding_provider(bad_provider)
