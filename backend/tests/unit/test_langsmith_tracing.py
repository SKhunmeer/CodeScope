"""Unit tests for optional LangSmith review tracing (Task 11)."""

from __future__ import annotations

from types import SimpleNamespace

from codescope.observability.langsmith_tracing import ReviewTracer, estimate_cost_usd


class FakeRunTree:
    instances: list["FakeRunTree"] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.children: list[FakeRunTree] = []
        self.posted = 0
        self.patched = 0
        self.ended: dict | None = None
        self.fail_patch = kwargs.get("name") == "boom"
        FakeRunTree.instances.append(self)

    def post(self) -> None:
        self.posted += 1

    def create_child(self, **kwargs) -> "FakeRunTree":
        child = FakeRunTree(**kwargs)
        self.children.append(child)
        return child

    def end(self, **kwargs) -> None:
        self.ended = kwargs

    def patch(self) -> None:
        if self.fail_patch:
            raise RuntimeError("network down")
        self.patched += 1


def test_disabled_tracer_is_noop() -> None:
    FakeRunTree.instances = []
    tracer = ReviewTracer(SimpleNamespace(langsmith_tracing=False))
    assert tracer.enabled is False
    trace = tracer.start_review(inputs={"secret": "x" * 1000})
    child = trace.add_child("retrieval")
    child.end(outputs={"ok": True})
    trace.end(outputs={"reviews": 1})
    assert FakeRunTree.instances == []


def test_disabled_without_api_key_fails_closed() -> None:
    tracer = ReviewTracer(SimpleNamespace(langsmith_tracing=True, langsmith_api_key=None))
    assert tracer.enabled is False


def test_enabled_tracer_builds_parent_child_tree_and_bounds_payloads() -> None:
    FakeRunTree.instances = []
    tracer = ReviewTracer(
        SimpleNamespace(
            langsmith_tracing=True,
            langsmith_api_key="test-key",
            langsmith_project="codescope-test",
            langsmith_endpoint=None,
        ),
        client=object(),
        run_tree_factory=FakeRunTree,
    )
    assert tracer.enabled is True
    trace = tracer.start_review(
        inputs={"diff": "D" * 2000, "pr": "123"},
        metadata={"api_key": "K" * 1000, "prompt_version": "v2"},
    )
    root = FakeRunTree.instances[0]
    assert root.posted == 1
    assert root.kwargs["session_name"] == "codescope-test"
    assert root.kwargs["inputs"]["diff"] == "D" * 500
    assert root.kwargs["extra"]["metadata"]["api_key"] == "K" * 500

    child = trace.add_child("llm_review", run_type="llm", inputs={"prompt": "P" * 800})
    assert len(root.children) == 1
    assert root.children[0].posted == 1
    assert root.children[0].kwargs["inputs"]["prompt"] == "P" * 500
    child.end(outputs={"latency_ms": 12.5, "output_chars": 100})

    trace.end(outputs={"review_id": "r1"})
    assert root.patched == 1
    assert root.ended["outputs"]["review_id"] == "r1"
    assert "latency_ms" in root.ended["outputs"]


def test_trace_failures_never_break_callers() -> None:
    FakeRunTree.instances = []
    tracer = ReviewTracer(
        SimpleNamespace(langsmith_tracing=True, langsmith_api_key="k"),
        client=object(),
        run_tree_factory=lambda **kw: (_ for _ in ()).throw(RuntimeError("init failed")),
    )
    trace = tracer.start_review(inputs={"a": 1})
    trace.end(outputs={"ok": True})

    working = ReviewTracer(
        SimpleNamespace(langsmith_tracing=True, langsmith_api_key="k"),
        client=object(),
        run_tree_factory=FakeRunTree,
    )
    trace2 = working.start_review(name="boom")
    trace2.end(outputs={"still": "ok"})


def test_estimate_cost_usd() -> None:
    assert estimate_cost_usd(None, None, input_cost_per_million=None, output_cost_per_million=None) is None
    assert estimate_cost_usd(None, None, input_cost_per_million=1.0, output_cost_per_million=2.0) is None
    assert estimate_cost_usd(1000, 500, input_cost_per_million=1.0, output_cost_per_million=2.0) == 0.002
    assert estimate_cost_usd(1000, None, input_cost_per_million=1.0, output_cost_per_million=None) == 0.001
