"""Configurable AI provider abstraction (Task 4).

One small interface, `AIProvider.complete_review`, hides every provider
quirk. Two HTTP providers ship: OpenAI-compatible chat completions and
Anthropic messages. Both use `httpx` with the same bounded retry rules
as the GitHub client: transient failures retry a bounded number of
times, rate limits carry a `Retry-After` hint and are not retried here,
auth and config failures are permanent.

Safety rules enforced here:

- API keys come only from settings (the environment). They are never
  logged, never included in error text, and never sent anywhere except
  the provider Authorization header.
- The provider returns raw text. Structured validation lives in
  `parse_review_output` and in the review service, never here, so a
  malformed response cannot become a half-saved finding.

Unit tests use injected `httpx.MockTransport` handlers or a fake
provider; no paid API access is needed to run the suite.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from codescope.observability.logging import get_logger

logger = get_logger(__name__)


class AIProviderError(Exception):
    """Base AI provider error. Messages never contain secrets."""


class AIProviderConfigError(AIProviderError):
    """Provider is not configured (missing key/model). Permanent."""


class AIProviderPermanentError(AIProviderError):
    """Auth/validation failure at the provider. Permanent, no retry."""


class AIProviderRateLimitError(AIProviderError):
    """Rate limited. Carries the provider hint when present."""

    def __init__(self, message: str = "AI provider rate limited", *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AIProviderTransientError(AIProviderError):
    """Transient/network/server failure. Retryable with bounds."""


@dataclass(frozen=True, slots=True)
class AIReviewOutput:
    """One raw provider completion, before structured validation."""

    text: str
    provider_name: str
    model_name: str


class AIProvider(Protocol):
    """Minimal contract the review service depends on."""

    provider_name: str
    model_name: str

    async def complete_review(self, *, system_prompt: str, user_prompt: str) -> AIReviewOutput:
        """Return the raw model text for one review request."""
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
        logger.warning("ai.provider_auth_failed", status_code=status)
        raise AIProviderPermanentError("AI provider authentication/authorization failed")
    if status == 429:
        raise AIProviderRateLimitError(retry_after_seconds=_parse_retry_after(resp.headers))
    if status == 400:
        raise AIProviderPermanentError("AI provider rejected the request (400)")
    raise AIProviderTransientError(f"AI provider error ({status})")


class _BaseHTTPProvider:
    """Shared bounded-retry HTTP plumbing for HTTP providers."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_name: str,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if not api_key:
            raise AIProviderConfigError("AI API key is required")
        if not model_name:
            raise AIProviderConfigError("AI model name is required")
        self.provider_name = "base"
        self.model_name = model_name
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._transport = transport
        self._sleep: Callable[[float], Awaitable[None]] = sleep or asyncio.sleep
        self._client: httpx.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _request_body(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise NotImplementedError

    def _extract_text(self, data: Any) -> str:
        raise NotImplementedError

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
                headers=self._headers(),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post_once(self, path: str, body: dict[str, Any]) -> Any:
        client = self._http_client()
        try:
            resp = await client.post(path, json=body)
        except httpx.TimeoutException as exc:
            raise AIProviderTransientError("AI provider request timed out") from exc
        except httpx.RequestError as exc:
            raise AIProviderTransientError("AI provider network/request error") from exc
        _raise_for_status(resp)
        try:
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            raise AIProviderTransientError("Invalid JSON response from AI provider") from exc

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        last_exc: AIProviderTransientError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                return await self._post_once(path, body)
            except AIProviderTransientError as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    delay = min(2.0**attempt, 4.0) + random.uniform(0, 0.25)  # noqa: S311 - jitter only
                    logger.warning("ai.provider_transient_retry", attempt=attempt + 1, delay_seconds=round(delay, 3))
                    await self._sleep(delay)
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    async def complete_review(self, *, system_prompt: str, user_prompt: str) -> AIReviewOutput:
        data = await self._post(self._path(), self._request_body(system_prompt=system_prompt, user_prompt=user_prompt))
        text = self._extract_text(data)
        return AIReviewOutput(text=text, provider_name=self.provider_name, model_name=self.model_name)

    def _path(self) -> str:
        raise NotImplementedError


class OpenAICompatibleProvider(_BaseHTTPProvider):
    """OpenAI chat completions shape (`POST /chat/completions`)."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.provider_name = "openai"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    def _path(self) -> str:
        return "/chat/completions"

    def _request_body(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        return {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }

    def _extract_text(self, data: Any) -> str:
        if not isinstance(data, dict):
            raise AIProviderTransientError("AI provider response malformed")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise AIProviderTransientError("AI provider response missing choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise AIProviderTransientError("AI provider response malformed choice")
        message = first.get("message")
        if not isinstance(message, dict):
            raise AIProviderTransientError("AI provider response missing message")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise AIProviderTransientError("AI provider response empty content")
        return content


class AnthropicProvider(_BaseHTTPProvider):
    """Anthropic messages shape (`POST /v1/messages`)."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.provider_name = "anthropic"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

    def _path(self) -> str:
        return "/v1/messages"

    def _request_body(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        return {
            "model": self.model_name,
            "max_tokens": 4096,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }

    def _extract_text(self, data: Any) -> str:
        if not isinstance(data, dict):
            raise AIProviderTransientError("AI provider response malformed")
        content = data.get("content")
        if not isinstance(content, list) or not content:
            raise AIProviderTransientError("AI provider response missing content")
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        joined = "".join(parts).strip()
        if not joined:
            raise AIProviderTransientError("AI provider response empty content")
        return joined


def build_provider(settings: Any) -> AIProvider:
    """Build the configured provider from settings. Fails closed.

    Returns a provider only when AI review is enabled, a known provider
    is selected, a model is set, and an API key is present. Anything
    else raises AIProviderConfigError so the caller can skip reviews
    instead of calling a half-configured provider.
    """
    provider_name = (getattr(settings, "ai_provider", "") or "").strip().lower()
    if provider_name in ("", "none"):
        raise AIProviderConfigError("AI provider is not configured")
    api_key = (getattr(settings, "ai_api_key", None) or "").strip()
    if not api_key:
        raise AIProviderConfigError("AI API key is not configured")
    model_name = (getattr(settings, "ai_model", "") or "").strip()
    if not model_name:
        raise AIProviderConfigError("AI model is not configured")
    timeout = float(getattr(settings, "ai_timeout_seconds", 60.0) or 60.0)
    max_retries = int(getattr(settings, "ai_max_retries", 2) or 0)
    override = (getattr(settings, "ai_api_base_url", None) or "").strip()

    if provider_name == "openai":
        return OpenAICompatibleProvider(
            api_key=api_key,
            base_url=override or "https://api.openai.com/v1",
            model_name=model_name,
            timeout_seconds=timeout,
            max_retries=max_retries,
        )
    if provider_name == "anthropic":
        return AnthropicProvider(
            api_key=api_key,
            base_url=override or "https://api.anthropic.com",
            model_name=model_name,
            timeout_seconds=timeout,
            max_retries=max_retries,
        )
    raise AIProviderConfigError(f"Unknown AI provider: {provider_name}")


def parse_review_output(text: str) -> dict[str, Any]:
    """Parse raw provider text into a JSON object. Raises on bad input.

    The review service validates the shape further. This helper only
    guarantees: non-empty text that parses to a JSON object. Code
    fences around the JSON are stripped because providers sometimes
    wrap output despite instructions.
    """
    stripped = (text or "").strip()
    if not stripped:
        raise AIProviderTransientError("AI provider returned empty output")
    if stripped.startswith("```"):
        # Strip a leading fence line and a trailing fence.
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    try:
        data = json.loads(stripped)
    except (json.JSONDecodeError, ValueError) as exc:
        raise AIProviderTransientError("AI provider returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise AIProviderTransientError("AI provider output is not a JSON object")
    return data


__all__ = [
    "AIProvider",
    "AIProviderConfigError",
    "AIProviderPermanentError",
    "AIProviderRateLimitError",
    "AIProviderTransientError",
    "AIReviewOutput",
    "AnthropicProvider",
    "OpenAICompatibleProvider",
    "build_provider",
    "parse_review_output",
]
