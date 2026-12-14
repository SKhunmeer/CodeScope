"""Unit tests for the AI provider abstraction (Task 4).

Uses httpx.MockTransport and a fake provider. No paid API, no network.
"""

from __future__ import annotations

import json

import httpx
import pytest

from codescope.ai.providers import (
    AIProviderConfigError,
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
    AnthropicProvider,
    OpenAICompatibleProvider,
    build_provider,
    parse_review_output,
)
from codescope.config import Settings


async def _ok_openai(request: httpx.Request):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"summary": "ok", "findings": []}
                        )
                    }
                }
            ]
        },
    )


async def _ok_anthropic(request: httpx.Request):
    return httpx.Response(
        200,
        json={
            "content": [
                {
                    "type": "text",
                    "text": json.dumps({"summary": "ok", "findings": []}),
                }
            ]
        },
    )


def _provider(cls, handler, **overrides):
    kwargs = dict(
        api_key="test-key-not-real",
        base_url="https://example.invalid/v1",
        model_name="test-model",
        transport=httpx.MockTransport(handler),
    )
    kwargs.update(overrides)
    return cls(**kwargs)


class TestOpenAIProvider:
    async def test_extracts_content(self):
        provider = _provider(OpenAICompatibleProvider, _ok_openai)
        out = await provider.complete_review(system_prompt="s", user_prompt="u")
        assert out.provider_name == "openai"
        assert json.loads(out.text)["summary"] == "ok"
        await provider.aclose()

    async def test_auth_failure_is_permanent(self):
        async def handler(request: httpx.Request):
            return httpx.Response(401, json={"error": "nope"})

        provider = _provider(OpenAICompatibleProvider, handler)
        with pytest.raises(AIProviderPermanentError):
            await provider.complete_review(system_prompt="s", user_prompt="u")
        await provider.aclose()

    async def test_rate_limit_carries_retry_after(self):
        async def handler(request: httpx.Request):
            return httpx.Response(429, headers={"retry-after": "17"})

        provider = _provider(OpenAICompatibleProvider, handler)
        with pytest.raises(AIProviderRateLimitError) as excinfo:
            await provider.complete_review(system_prompt="s", user_prompt="u")
        assert excinfo.value.retry_after_seconds == 17.0
        await provider.aclose()

    async def test_transient_retries_then_succeeds(self):
        calls = {"n": 0}

        async def handler(request: httpx.Request):
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(502)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": json.dumps({"summary": "ok", "findings": []})}}
                    ]
                },
            )

        slept: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            slept.append(seconds)

        provider = _provider(
            OpenAICompatibleProvider, handler, max_retries=2, sleep=fake_sleep
        )
        out = await provider.complete_review(system_prompt="s", user_prompt="u")
        assert calls["n"] == 2
        assert out.text
        await provider.aclose()

    async def test_transient_exhausts_retries(self):
        async def handler(request: httpx.Request):
            return httpx.Response(503)

        async def fake_sleep(seconds: float) -> None:
            pass

        provider = _provider(
            OpenAICompatibleProvider, handler, max_retries=1, sleep=fake_sleep
        )
        with pytest.raises(AIProviderTransientError):
            await provider.complete_review(system_prompt="s", user_prompt="u")
        await provider.aclose()

    async def test_timeout_is_transient(self):
        async def handler(request: httpx.Request):
            raise httpx.ReadTimeout("t", request=request)

        provider = _provider(
            OpenAICompatibleProvider, handler, max_retries=0
        )
        with pytest.raises(AIProviderTransientError):
            await provider.complete_review(system_prompt="s", user_prompt="u")
        await provider.aclose()


class TestAnthropicProvider:
    async def test_extracts_text_blocks(self):
        provider = _provider(AnthropicProvider, _ok_anthropic)
        out = await provider.complete_review(system_prompt="s", user_prompt="u")
        assert out.provider_name == "anthropic"
        assert json.loads(out.text)["findings"] == []
        await provider.aclose()

    async def test_missing_key_fails_at_construction(self):
        with pytest.raises(AIProviderConfigError):
            _provider(AnthropicProvider, _ok_anthropic, api_key="")


class TestBuildProvider:
    def _settings(self, **overrides) -> Settings:
        base = dict(
            database_url="postgresql+asyncpg://u:p@localhost:5433/db",
            redis_url="redis://localhost:6380/0",
            environment="test",
        )
        base.update(overrides)
        return Settings(**base)

    def test_none_provider_rejected(self):
        with pytest.raises(AIProviderConfigError):
            build_provider(self._settings(ai_provider="none"))

    def test_missing_key_rejected(self):
        with pytest.raises(AIProviderConfigError):
            build_provider(
                self._settings(ai_provider="openai", ai_model="m", ai_api_key=None)
            )

    def test_missing_model_rejected(self):
        with pytest.raises(AIProviderConfigError):
            build_provider(
                self._settings(ai_provider="openai", ai_model="", ai_api_key="k")
            )

    def test_unknown_provider_rejected(self):
        with pytest.raises(AIProviderConfigError):
            build_provider(
                self._settings(ai_provider="unknown", ai_model="m", ai_api_key="k")
            )

    def test_openai_builds(self):
        provider = build_provider(
            self._settings(ai_provider="openai", ai_model="m", ai_api_key="k")
        )
        assert provider.provider_name == "openai"
        assert provider.model_name == "m"


class TestParseReviewOutput:
    def test_plain_json(self):
        assert parse_review_output('{"summary": "s", "findings": []}')["summary"] == "s"

    def test_fenced_json(self):
        text = '```json\n{"summary": "s", "findings": []}\n```'
        assert parse_review_output(text)["summary"] == "s"

    def test_invalid_json_rejected(self):
        with pytest.raises(AIProviderTransientError):
            parse_review_output("not json at all")

    def test_empty_rejected(self):
        with pytest.raises(AIProviderTransientError):
            parse_review_output("   ")

    def test_non_object_rejected(self):
        with pytest.raises(AIProviderTransientError):
            parse_review_output('["a", "b"]')

    def test_error_never_contains_key(self):
        key = "sk-secret-should-not-appear"
        with pytest.raises(AIProviderTransientError) as excinfo:
            parse_review_output("garbage " + key)
        assert key not in str(excinfo.value)
