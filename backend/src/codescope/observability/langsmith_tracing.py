"""Optional LangSmith tracing for the AI/RAG review pipeline (Task 11).

``docs/observability.md`` names LangSmith as the primary trace plane for
the review pipeline. This module wraps the LangSmith SDK behind a small
interface:

- Disabled (default, or no API key): every call is a no-op and the SDK
  is never imported.
- Enabled: one parent run per review with child runs for retrieval,
  prompt construction, the LLM call, and validation. Traces keep the
  parent/child run tree across async steps.
- Tracing is best-effort and never breaks a review: SDK or network
  errors are logged by exception type only and swallowed.
- Inputs are bounded metadata only (PR ids, file names, counts, prompt
  version, model/provider, token counts, latency, errors). Prompt bodies,
  diffs, chunk bodies, and API keys are never sent.

Run tree posting uses the synchronous LangSmith client in the worker
thread (workers are async; calls are short and wrapped in ``asyncio``
friendly code by the caller's single event loop). Failures never surface.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_langsmith_trace

logger = get_logger(__name__)

_MAX_STRING = 500


def _safe_value(value: Any) -> Any:
    """Bound strings and recurse into simple containers for trace payloads."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:_MAX_STRING]
    if isinstance(value, dict):
        return {str(k)[:100]: _safe_value(v) for k, v in list(value.items())[:50]}
    if isinstance(value, (list, tuple)):
        return [_safe_value(v) for v in list(value)[:50]]
    return str(value)[:_MAX_STRING]


def _safe_dict(data: dict[str, Any] | None) -> dict[str, Any]:
    if not data:
        return {}
    return {str(k)[:100]: _safe_value(v) for k, v in data.items()}


def estimate_cost_usd(
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    input_cost_per_million: float | None,
    output_cost_per_million: float | None,
) -> float | None:
    """Estimate cost only when both token count and price are known."""
    if input_cost_per_million is None and output_cost_per_million is None:
        return None
    if input_tokens is None and output_tokens is None:
        return None
    cost = 0.0
    if input_tokens is not None and input_cost_per_million is not None:
        cost += input_tokens * input_cost_per_million / 1_000_000
    if output_tokens is not None and output_cost_per_million is not None:
        cost += output_tokens * output_cost_per_million / 1_000_000
    return round(cost, 8)


@dataclass
class _NoopSpan:
    name: str
    outputs: dict[str, Any] = field(default_factory=dict)

    def end(
        self,
        *,
        outputs: dict[str, Any] | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:  # noqa: ARG002 - interface parity
        if outputs:
            self.outputs.update(outputs)


@dataclass
class _NoopTrace:
    root: _NoopSpan
    inputs: dict[str, Any]
    metadata: dict[str, Any]

    def add_child(
        self,
        name: str,
        *,
        run_type: str = "chain",
        inputs: dict[str, Any] | None = None,  # noqa: ARG002
        metadata: dict[str, Any] | None = None,  # noqa: ARG002
    ) -> _NoopSpan:
        return _NoopSpan(name=name)

    def end(
        self,
        *,
        outputs: dict[str, Any] | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:  # noqa: ARG002
        if outputs:
            self.root.outputs.update(outputs)


class _LangSmithSpan:
    def __init__(self, run: Any) -> None:
        self._run = run
        self._ended = False

    def end(
        self,
        *,
        outputs: dict[str, Any] | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            self._run.end(
                outputs=_safe_dict(outputs) or None,
                error=error,
                metadata=_safe_dict(metadata) or None,
            )
            self._run.patch()
        except Exception as exc:  # noqa: BLE001 - tracing must not break reviews
            record_langsmith_trace("patch_failed")
            logger.warning("langsmith.trace_patch_failed", error_type=type(exc).__name__)


class _LangSmithTrace:
    def __init__(self, run: Any) -> None:
        self._run = run
        self._ended = False
        self._started = time.monotonic()

    def add_child(
        self,
        name: str,
        *,
        run_type: str = "chain",
        inputs: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> _LangSmithSpan:
        try:
            child = self._run.create_child(
                name=name,
                run_type=run_type,
                inputs=_safe_dict(inputs) or None,
                extra={"metadata": _safe_dict(metadata)} if metadata else None,
            )
            child.post()
            return _LangSmithSpan(child)
        except Exception as exc:  # noqa: BLE001
            record_langsmith_trace("child_failed")
            logger.warning("langsmith.trace_child_failed", error_type=type(exc).__name__)
            return _NoopSpan(name=name)

    def end(
        self,
        *,
        outputs: dict[str, Any] | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            final_outputs = _safe_dict(outputs)
            final_outputs.setdefault("latency_ms", round((time.monotonic() - self._started) * 1000, 2))
            self._run.end(
                outputs=final_outputs or None,
                error=error,
                metadata=_safe_dict(metadata) or None,
            )
            self._run.patch()
            record_langsmith_trace("ok")
        except Exception as exc:  # noqa: BLE001
            record_langsmith_trace("end_failed")
            logger.warning("langsmith.trace_end_failed", error_type=type(exc).__name__)


class ReviewTracer:
    """Build review trace handles. Disabled instances are pure no-ops."""

    def __init__(
        self,
        settings: Any,
        *,
        client: Any | None = None,
        run_tree_factory: Any | None = None,
    ) -> None:
        self.enabled = bool(getattr(settings, "langsmith_tracing", False))
        api_key = (getattr(settings, "langsmith_api_key", None) or "").strip()
        self.project_name = (getattr(settings, "langsmith_project", "codescope") or "codescope").strip()
        self._client = client
        self._run_tree_factory = run_tree_factory
        if self.enabled and not api_key and client is None:
            logger.warning("langsmith.disabled_missing_api_key")
            self.enabled = False
        if self.enabled and self._client is None:
            try:
                from langsmith import Client

                endpoint = (getattr(settings, "langsmith_endpoint", None) or "").strip() or None
                self._client = Client(api_key=api_key, api_url=endpoint)
            except Exception as exc:  # noqa: BLE001 - optional dependency/init failure
                logger.warning("langsmith.disabled_init_failed", error_type=type(exc).__name__)
                self.enabled = False
        if self.enabled and self._run_tree_factory is None:
            try:
                from langsmith.run_trees import RunTree

                self._run_tree_factory = RunTree
            except Exception as exc:  # noqa: BLE001
                logger.warning("langsmith.disabled_import_failed", error_type=type(exc).__name__)
                self.enabled = False

    def start_review(
        self,
        *,
        name: str = "codescope_pull_request_review",
        inputs: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> Any:
        safe_inputs = _safe_dict(inputs)
        safe_metadata = _safe_dict(metadata)
        if not self.enabled or self._run_tree_factory is None:
            record_langsmith_trace("disabled")
            return _NoopTrace(
                root=_NoopSpan(name=name),
                inputs=safe_inputs,
                metadata=safe_metadata,
            )
        try:
            run = self._run_tree_factory(
                name=name,
                run_type="chain",
                inputs=safe_inputs or None,
                extra={"metadata": safe_metadata},
                tags=tags or ["codescope", "ai_review"],
                session_name=self.project_name,
                ls_client=self._client,
                start_time=datetime.now(UTC),
            )
            run.post()
            record_langsmith_trace("started")
            return _LangSmithTrace(run)
        except Exception as exc:  # noqa: BLE001
            record_langsmith_trace("start_failed")
            logger.warning("langsmith.trace_start_failed", error_type=type(exc).__name__)
            return _NoopTrace(root=_NoopSpan(name=name), inputs=safe_inputs, metadata=safe_metadata)

    def aclose(self) -> None:
        """Close the LangSmith client during worker shutdown, if supported."""
        if self._client is None:
            return
        close = getattr(self._client, "close", None)
        if close is None:
            return
        try:
            close()
        except Exception as exc:  # noqa: BLE001 - shutdown must not fail the worker
            logger.warning("langsmith.close_failed", error_type=type(exc).__name__)


__all__ = ["ReviewTracer", "estimate_cost_usd"]
