"""Embedding provider for repository indexing and retrieval (Task 11).

One small interface, ``EmbeddingProvider.embed_texts``, over an
OpenAI-compatible ``POST /embeddings`` endpoint. Rules mirror the review
provider: API keys come only from settings and are never logged; transient
failures retry a bounded number of times; rate limits carry a hint and are
not retried here; vectors are validated for count, dimension, and finite
values before they reach the database.

Dimensions must match the configured schema dimension (1536). A provider
that returns another size fails closed instead of writing bad vectors.
"""

from __future__ import annotations

import asyncio
import math
import random
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx

from codescope.ai.providers import (
    AIProviderConfigError,
    AIProviderError,
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
)
from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_embedding_request

logger = get_logger(__name__)

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


class EmbeddingProvider(Protocol):
    provider_name: str
    model_name: str
    dimensions: int

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text, in input order."""
        ...

    async def aclose(self) -> None:
        ...


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def _raise_for_status(resp: httpx.Response) -> None:
    status = resp.status_code
    if 200 <= status < 300:
        return
    if status in (401, 403):
        logger.warning("ai.embedding_auth_failed", status_code=status)
        raise AIProviderPermanentError("Embedding provider authentication/authorization failed")
    if status == 429:
        raise AIProviderRateLimitError(
            "Embedding provider rate limited",
            retry_after_seconds=_parse_retry_after(resp.headers),
        )
    if status in (400, 404, 422):
        raise AIProviderPermanentError(f"Embedding provider rejected the request ({status})")
    raise AIProviderTransientError(f"Embedding provider error ({status})")


class OpenAICompatibleEmbeddingProvider:
    """OpenAI-compatible embeddings client with batching and bounded retries."""

    provider_name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_name: str,
        dimensions: int = 1536,
        batch_size: int = 64,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if not api_key:
            raise AIProviderConfigError("Embedding API key is required")
        if not model_name:
            raise AIProviderConfigError("Embedding model name is required")
        if dimensions < 1:
            raise AIProviderConfigError("Embedding dimensions must be >= 1")
        if batch_size < 1:
            raise AIProviderConfigError("Embedding batch size must be >= 1")
        self.model_name = model_name
        self.dimensions = dimensions
        self._api_key = api_key
        self._batch_size = batch_size
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._transport = transport
        self._sleep: Callable[[float], Awaitable[None]] = sleep or asyncio.sleep
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post_once(self, texts: list[str]) -> Any:
        body = {
            "model": self.model_name,
            "input": texts,
            "dimensions": self.dimensions,
        }
        try:
            resp = await self._client.post("/embeddings", json=body)
        except httpx.TimeoutException as exc:
            record_embedding_request("timeout")
            raise AIProviderTransientError("Embedding provider request timed out") from exc
        except httpx.RequestError as exc:
            record_embedding_request("network_error")
            raise AIProviderTransientError("Embedding provider network/request error") from exc
        try:
            _raise_for_status(resp)
        except AIProviderRateLimitError:
            record_embedding_request("rate_limited")
            raise
        except AIProviderPermanentError:
            record_embedding_request("permanent_error")
            raise
        except AIProviderTransientError:
            record_embedding_request("transient_error")
            raise
        try:
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            record_embedding_request("invalid_json")
            raise AIProviderTransientError("Invalid JSON response from embedding provider") from exc
        record_embedding_request("ok")
        return payload

    async def _post(self, texts: list[str]) -> Any:
        for attempt in range(self._max_retries + 1):
            try:
                return await self._post_once(texts)
            except AIProviderTransientError:
                if attempt < self._max_retries:
                    delay = min(2.0**attempt, 4.0) + random.uniform(0, 0.25)  # noqa: S311 - jitter
                    logger.warning(
                        "ai.embedding_transient_retry",
                        attempt=attempt + 1,
                        delay_seconds=round(delay, 3),
                    )
                    await self._sleep(delay)
                    continue
                raise
        raise AIProviderTransientError("Embedding provider retries exhausted")

    def _validate_vectors(self, data: Any, expected: int) -> list[list[float]]:
        try:
            return self._validate_vectors_inner(data, expected)
        except AIProviderTransientError:
            record_embedding_request("invalid_response")
            raise

    def _validate_vectors_inner(self, data: Any, expected: int) -> list[list[float]]:
        if not isinstance(data, dict):
            raise AIProviderTransientError("Embedding provider response malformed")
        items = data.get("data")
        if not isinstance(items, list) or len(items) != expected:
            raise AIProviderTransientError("Embedding provider response count mismatch")
        ordered: list[list[float] | None] = [None] * expected
        for position, item in enumerate(items):
            if not isinstance(item, dict):
                raise AIProviderTransientError("Embedding provider response item malformed")
            index = item.get("index", position)
            if not isinstance(index, int) or index < 0 or index >= expected:
                raise AIProviderTransientError("Embedding provider response bad index")
            vector = item.get("embedding")
            if not isinstance(vector, list) or len(vector) != self.dimensions:
                raise AIProviderTransientError("Embedding provider vector dimension mismatch")
            floats: list[float] = []
            for value in vector:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise AIProviderTransientError("Embedding provider vector has non-numeric value")
                number = float(value)
                if not math.isfinite(number):
                    raise AIProviderTransientError("Embedding provider vector has non-finite value")
                floats.append(number)
            ordered[index] = floats
        if any(vector is None for vector in ordered):
            raise AIProviderTransientError("Embedding provider response missing vectors")
        return [vector for vector in ordered if vector is not None]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            data = await self._post(batch)
            vectors.extend(self._validate_vectors(data, len(batch)))
        return vectors


def build_embedding_provider(settings: Any) -> EmbeddingProvider:
    """Build the configured embedding provider. Fails closed when unset."""
    if not getattr(settings, "rag_enabled", False):
        raise AIProviderConfigError("RAG is not enabled")
    provider_name = (getattr(settings, "ai_embedding_provider", "openai") or "openai").strip().lower()
    if provider_name != "openai":
        raise AIProviderConfigError(f"Unknown embedding provider: {provider_name}")
    model_name = (getattr(settings, "ai_embedding_model", "") or "").strip()
    if not model_name:
        raise AIProviderConfigError("Embedding model is not configured")
    api_key = (
        getattr(settings, "ai_embedding_api_key", None)
        or getattr(settings, "ai_api_key", None)
        or ""
    ).strip()
    if not api_key:
        raise AIProviderConfigError("Embedding API key is not configured")
    override = (getattr(settings, "ai_embedding_base_url", None) or "").strip()
    if not override and (getattr(settings, "ai_provider", "") or "").strip().lower() == "openai":
        override = (getattr(settings, "ai_api_base_url", None) or "").strip()
    base_url = override or DEFAULT_OPENAI_BASE_URL
    return OpenAICompatibleEmbeddingProvider(
        api_key=api_key,
        base_url=base_url,
        model_name=model_name,
        dimensions=int(getattr(settings, "ai_embedding_dimensions", 1536)),
        batch_size=int(getattr(settings, "ai_embedding_batch_size", 64)),
        timeout_seconds=float(getattr(settings, "ai_timeout_seconds", 60.0) or 60.0),
        max_retries=int(getattr(settings, "ai_max_retries", 2) or 0),
    )


__all__ = [
    "EmbeddingProvider",
    "OpenAICompatibleEmbeddingProvider",
    "build_embedding_provider",
]
