# CodeScope Observability Architecture

## Two separate observability planes

### 1. LLM / AI review pipeline — LangSmith (primary)

LangSmith is the **primary** observability and tracing platform for
CodeScope's AI/LLM review pipeline. It is not replaced by
OpenTelemetry, Prometheus, or Grafana.

LangSmith must trace the complete AI review workflow:

- retrieval (RAG)
- prompt construction
- LLM calls
- structured output validation
- retries
- review generation

Each traced run records, wherever available:

- model and provider
- prompt version
- input and output token counts
- latency
- errors
- estimated LLM cost

Trace relationships must be preserved across multi-step and
asynchronous review execution (parent/child run tree propagated
through async steps).

### When LangSmith is integrated — exact timing

**Not in Milestone 0.** No LangSmith dependency, configuration,
API key, or tracing calls are added during the infrastructure
milestone.

LangSmith is integrated at the **start of the LLM orchestration /
RAG pipeline milestone**, before the first real retrieval, prompt
construction, or LLM call code is written for reviews. That
milestone will:

1. Add the LangSmith dependency and environment configuration
   (`LANGSMITH_API_KEY` via secret management — never committed,
   `LANGSMITH_TRACING`, project name).
2. Wrap the full review workflow in a LangSmith run tree:
   retrieval -> prompt construction -> LLM call -> structured
   output validation -> retries -> review generation.
3. Propagate the parent run across asynchronous steps.
4. Record model/provider, prompt version, tokens, latency,
   errors, and estimated cost as run metadata/tags.

### 2. Backend infrastructure — OpenTelemetry + Prometheus (separate)

OpenTelemetry covers backend infrastructure observability only
(FastAPI, PostgreSQL, Redis instrumentation, W3C trace propagation,
configurable OTLP export, disableable via environment). It must
not replace LangSmith, and LLM review traces do not belong in it.

Prometheus metrics at `/metrics` (HTTP count/latency/errors,
database and Redis connectivity gauges) and any future Grafana
dashboards are optional backend monitoring tools. They are not
substitutes for LangSmith.

The two planes are kept separate by design; they may share
correlation/request IDs for cross-referencing, but neither
replaces the other.

## Milestone 0 scope (this document)

Foundation only: structured JSON logging with request/correlation
IDs, OpenTelemetry backend instrumentation, Prometheus HTTP/DB/
Redis metrics. No LangSmith integration, no Grafana deployment,
no LLM tracing — those arrive with the LLM orchestration milestone
as specified above.

## Future backend metrics (post-M0)

- Job queue latency, worker processing duration
- Repository indexing duration
- Cache hit/miss ratio

LLM-side measurements (retrieval latency, embedding duration,
LLM latency/tokens/cost, end-to-end PR review duration) belong
to the LangSmith-traced review pipeline when it is implemented.
