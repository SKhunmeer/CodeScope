# GitHub webhooks: receipt, storage, and processing (Tasks 3.3 + 3.4 + 5)

## GitHub review publishing (Task 5)

Publishing is off by default (`GITHUB_REVIEW_PUBLISHING_ENABLED=false`).
It needs **pull_requests: write** permission on the GitHub App installation.

Flow:

1. The dispatcher, in the receipt transaction, creates a `pending`
   publication row for each completed AI review (intent only, no network).
2. The existing webhook worker claims rows in a short transaction
   (`FOR UPDATE SKIP LOCKED` on PostgreSQL, with a lease), commits, then
   loads the review and calls GitHub with no transaction open.
3. Before posting, the service checks the live PR head. A stale, closed,
   or superseded review is never posted.
4. One GitHub review is created per AI review with `event=COMMENT`
   (never approve or request changes from AI severity).
5. Findings map to inline comments only when their line exists in the
   stored diff. Otherwise they appear in the summary with a reason.
6. If a POST outcome is uncertain (timeout/transient), the row becomes
   `reconciling`. The next attempt searches GitHub reviews for the
   review marker before posting again. There is no blind re-POST.

Statuses: `pending`, `publishing`, `reconciling`, `partially_published`,
`published`, `retry`, `failed`, `superseded`.

Delivery is at-least-once with reconciliation, not exactly-once. GitHub
has no idempotency key for review creation, so a narrow race can still
create a duplicate if two markers are created at once. Logs and metrics
use fixed reason codes only; tokens and GitHub response bodies are never
stored.

Settings: `GITHUB_REVIEW_PUBLISHING_ENABLED`,
`GITHUB_REVIEW_MAX_COMMENTS_PER_REVIEW` (default 100),
`GITHUB_REVIEW_MAX_SUMMARY_CHARS` (default 60000, GitHub limit 65536).
Retries reuse the webhook worker limits.

This document describes the full webhook flow: CodeScope receives a
GitHub webhook, proves it really came from GitHub, stores it durably
exactly once (Task 3.3), and then processes it in a background worker
(Task 3.4). Processing never runs in the API request; it runs in the
separate `codescope-webhook-worker` process.

## Endpoint

`POST /webhooks/github`

GitHub sends these headers (plus the JSON body):

| Header | Use |
|---|---|
| `X-Hub-Signature-256` | HMAC-SHA256 signature over the exact raw body |
| `X-GitHub-Delivery` | Unique ID for this delivery (idempotency key) |
| `X-GitHub-Event` | Event type, e.g. `installation`, `installation_repositories`, `push` |

## Order of checks (security-critical)

1. **Body size.** The raw body is read with a cap
   (`GITHUB_WEBHOOK_MAX_BODY_BYTES`, default 5 MiB). Bytes are counted
   as they stream in; over the cap → `413`. `Content-Length` is never
   trusted alone.
2. **Signature.** `X-Hub-Signature-256` is verified against the exact
   raw bytes before anything is parsed or stored.
   - Secret not configured (`GITHUB_WEBHOOK_SECRET` unset) → `500`,
     fail closed in every environment. There is no development bypass.
   - Missing, malformed, or wrong signature → `401`.
   - Error messages never contain the secret or the presented signature.
3. **Delivery headers.** `X-GitHub-Delivery` and `X-GitHub-Event` are
   required and length-bounded → `400` when missing or invalid.
4. **JSON validation.** The body must parse to a JSON object → `400`
   when empty, invalid JSON, or not an object.
5. **Storage.** The receipt is stored (see below).

## Storage and idempotency

Table: `github_webhook_receipts` (migration `ba908f86b954`).

| Column | Meaning |
|---|---|
| `id` | CodeScope UUID (primary key) |
| `github_delivery_id` | GitHub delivery ID, **unique** |
| `event_type` | `X-GitHub-Event` value |
| `payload` | Parsed JSON body (JSONB on PostgreSQL) |
| `payload_size_bytes` | Raw body size in bytes |
| `github_installation_id` | `payload.installation.id` when a positive integer, else null |
| `processing_status` | `received` at ingestion time; the worker later moves it to `processing`, then `completed`, `ignored`, `failed`, or `retry` (see Processing) |
| `created_at`, `updated_at` | UTC timestamps |

Migration `a720e96e8053` adds the processing lifecycle columns on the
same row: `attempt_count`, `max_attempts`, `last_error` (bounded,
sanitized; never secret or payload data), `next_retry_at`,
`processing_started_at`, `last_attempt_at`, `completed_at`, and the
worker lease columns `claimed_by` / `claim_expires_at`, plus check
constraints and polling indexes. Existing rows keep `received` with
`attempt_count = 0` and `max_attempts = 5`.

GitHub redelivers events (for example after a timeout). The same
delivery ID must never create a second row:

- First delivery → `202`, body has `duplicate: false`.
- Redelivery → `200`, body has `duplicate: true` and the **original**
  receipt ID.

The insert runs inside a savepoint. A unique-constraint conflict rolls
back only that insert, then the service loads the existing receipt and
returns it. The caller's transaction is never poisoned.

No organization is stored at receipt time and no association is created
from a bare event. Which organization an event belongs to is decided by
the later processing step through the installation lifecycle service,
which keeps the Task 3.2 rule: a bare GitHub ID never creates an
association by itself.

## Response

```json
{
  "receipt_id": "…",
  "github_delivery_id": "…",
  "event_type": "installation",
  "processing_status": "received",
  "duplicate": false
}
```

Errors use the standard envelope
`{"error": {"code": …, "message": …, "details": …}}`.

| Status | Meaning |
|---|---|
| `202` | Stored (first delivery) |
| `200` | Already stored (redelivery) |
| `400` | Missing delivery headers, or malformed JSON body |
| `401` | Missing or invalid signature |
| `413` | Body over `GITHUB_WEBHOOK_MAX_BODY_BYTES` |
| `500` | Webhook secret not configured |

## Configuration

Ingestion:

| Variable | Meaning |
|---|---|
| `GITHUB_WEBHOOK_SECRET` | Shared secret from the GitHub App webhook settings. Required by this endpoint; verification fails closed when unset. |
| `GITHUB_WEBHOOK_MAX_BODY_BYTES` | Maximum accepted body size in bytes. Default `5242880` (5 MiB). |

Set the same secret value in the GitHub App settings (Webhook secret)
and in your local `.env`. Never commit a real value.

Processing worker (separate process, disabled by default):

| Variable | Meaning |
|---|---|
| `WEBHOOK_WORKER_ENABLED` | Must be `true` to start the poll loop. `--once` runs one batch without it. |
| `WEBHOOK_WORKER_POLL_INTERVAL_SECONDS` | Idle polling interval. Default `2.0`. |
| `WEBHOOK_WORKER_BATCH_SIZE` | Max receipts claimed per cycle. Default `10`. |
| `WEBHOOK_WORKER_CONCURRENCY` | Max receipts processed at once per process. Default `5`. |
| `WEBHOOK_WORKER_MAX_ATTEMPTS` | Max attempts per receipt before `failed`. Default `5`. |
| `WEBHOOK_WORKER_INITIAL_RETRY_DELAY_SECONDS` | First retry delay; doubles each attempt. Default `5.0`. |
| `WEBHOOK_WORKER_MAX_RETRY_DELAY_SECONDS` | Cap for retry delays and `Retry-After` hints. Default `300.0`. |
| `WEBHOOK_WORKER_STALE_TIMEOUT_SECONDS` | Worker lease length. Default `300.0`. |

## Processing (Task 3.4)

Run the worker as its own process (never inside the API):

```
codescope-webhook-worker            # poll loop; needs WEBHOOK_WORKER_ENABLED=true
codescope-webhook-worker --once     # one batch, then exit
```

PostgreSQL is the durable queue. The worker claims a batch in a short
transaction — on PostgreSQL with `SELECT ... FOR UPDATE SKIP LOCKED`,
so two workers never claim the same row — and commits the claim before
any GitHub call, so no database lock is held during processing. Each
receipt is then dispatched in its own transaction with bounded
concurrency, and the outcome commits with the business writes.

Statuses: `received -> processing -> completed`,
`processing -> retry` (bounded exponential backoff persisted on the
row, surviving restarts), `processing -> failed` (permanent failure
or attempts exhausted), and `received -> ignored` (unsupported event
or no trusted installation row). A `processing` row whose lease
(`claim_expires_at`) has expired is claimable again, so a crashed
worker's rows recover on the next poll with no separate sweeper.

Dispatch rules (`webhook_dispatcher.py`), reusing the Task 3.2
services and resolving the organization only from the trusted
`github_installations` row, never from payload fields:

- `installation` actions `suspend`, `unsuspend`, `deleted`, and
  `new_permissions_accepted` call the installation lifecycle service.
- `installation.created` never associates an installation (Task 3.2
  rule). It refreshes a known row's account fields, or is ignored
  with reason `installation_not_associated`.
- `installation_repositories` (`added`/`removed`) runs a full
  reconciliation through the repository sync service; GitHub stays
  the source of truth.
- `pull_request` actions `opened`, `synchronize`, `reopened`, and
  `closed` persist pull request state in `pull_requests` through
  `PullRequestWebhookService` (migration `0ffbf9ba4f49`). The
  organization comes only from the trusted installation row, and the
  repository must belong to that installation and organization;
  a missing installation/repository (or an inactive repository) is
  `ignored`, an ownership conflict is `failed`. Any other PR action
  is `ignored` as unsupported. Repeated deliveries and repeated
  `synchronize` events upsert one row per PR. No diff is fetched and
  no review comment is published (later tasks).
- Task 3 file ingestion: `opened`, `synchronize`, and `reopened`
  events also fetch PR details and changed files from GitHub in the
  same worker transaction (migration `83dc7ff2e7d8`) and upsert rows
  in `pull_request_files`. `closed` stays metadata-only. The fetch
  uses `GET /repos/{owner}/{repo}/pulls/{number}` and
  `GET /repos/{owner}/{repo}/pulls/{number}/files` (paginated, capped
  at GitHub's 3000-file limit) with the existing installation token.
  A failed pginaation aborts with no file writes and retries through
  the worker; a capped listing records `truncated` sync state on the
  PR row instead of silently dropping files. No AI review or GitHub
  comment is published.
- Task 4 AI review: when enabled (see the AI review settings in
  `config.py`), the same
  `opened`/`synchronize`/`reopened` events run an AI review in the
  same worker transaction after file ingestion, through
  `PullRequestReviewService` (migration `f9015c77d9c3`). The provider
  is selected from settings (`AI_PROVIDER`, `AI_MODEL`,
  `AI_API_KEY`, `AI_TIMEOUT_SECONDS`, `AI_MAX_RETRIES`); reviews run
  only when `AI_REVIEW_ENABLED=true` and a provider is configured,
  otherwise they are skipped. One review exists per (PR, reviewed
  head SHA, prompt version), so a commit is never reviewed twice and
  a new push is a new review. Results land in `pull_request_reviews`
  and `review_findings`. Provider transient/rate-limit failures map
  to the worker's retry machinery; auth/config failures fail the
  receipt permanently. No GitHub review comment is published.
- Unknown installation, and every unsupported event/action (for
  example `ping`, `push`), becomes `ignored`
  and is never retried. Future events register one handler each in
  the dispatcher; claiming and retry behavior do not change.
- Permanent errors (malformed payload, ownership conflict, GitHub
  auth/config failure) become `failed`. Transient errors (GitHub
  rate-limit/transient, database outage) become `retry` with backoff
  (a `Retry-After` hint wins, capped at the configured maximum), or
  `failed` once attempts are exhausted. One bad receipt never stops
  the batch.

Delivery is at-least-once: a crash after a business write but before
the outcome commit re-runs the handler. All handlers used here are
idempotent (Task 3.2 rules), so re-runs converge. Stored error text is
sanitized: typed errors store only their short reason, and unexpected
exceptions store only the exception type name — never raw messages,
secrets, signatures, tokens, or payload dumps.

Graceful shutdown: SIGINT/SIGTERM stop the poll loop after the current
batch finishes; engines and pools then close.

## Components

| Piece | File |
|---|---|
| Signature verifier | `backend/src/codescope/integrations/github/webhook_signature.py` |
| Receipt model | `backend/src/codescope/infrastructure/database/models/github_webhook_receipt.py` |
| Migration | `backend/migrations/versions/ba908f86b954_github_webhook_receipts.py` |
| Schemas | `backend/src/codescope/api/v1/webhook_schemas.py` |
| Ingestion service | `backend/src/codescope/services/github_webhook_ingestion.py` |
| Service errors | `backend/src/codescope/services/github_webhook_errors.py` |
| Endpoint | `backend/src/codescope/api/v1/webhooks.py` |
| Processing errors | `backend/src/codescope/services/webhook_processing_errors.py` |
| Receipt store (claim + transitions) | `backend/src/codescope/services/webhook_receipt_store.py` |
| Dispatcher | `backend/src/codescope/services/webhook_dispatcher.py` |
| Pull request persistence | `backend/src/codescope/services/pull_request_webhooks.py` |
| Pull request files sync | `backend/src/codescope/services/pull_request_files.py` |
| Pull request files model | `backend/src/codescope/infrastructure/database/models/pull_request_file.py` |
| Pull request model | `backend/src/codescope/infrastructure/database/models/pull_request.py` |
| Worker loop | `backend/src/codescope/services/webhook_worker.py` |
| Worker entry point | `backend/src/codescope/webhook_worker.py` (`codescope-webhook-worker`) |
| Migration | `backend/migrations/versions/a1b2c3d4e5f6_review_publications.py` |
| Publishing service | `backend/src/codescope/services/github_review_publishing.py` |
| Diff mapping | `backend/src/codescope/services/github_review_diff.py` |
| Summary builder | `backend/src/codescope/services/github_review_summary.py` |
| Lifecycle migration | `backend/migrations/versions/a720e96e8053_webhook_receipt_processing_lifecycle.py` |

## Tests

- `backend/tests/unit/test_github_webhook_signature.py` — verifier:
  valid, missing secret, missing/malformed/wrong signature, no leaks.
- `backend/tests/unit/test_github_webhooks.py` — payload parsing,
  service idempotency, and HTTP behavior (202/200 duplicate, 400, 401,
  413, 500; nothing stored on failure). Runs on SQLite through the real
  session path; skips if `aiosqlite` is not installed.
- `backend/tests/integration/test_github_webhook_receipts.py` — same
  service flow on real PostgreSQL (JSONB payload, duplicate delivery).
  Skips cleanly when no test database is configured, like the other
  integration tests.
- `backend/tests/unit/test_github_webhook_processing.py` — dispatcher
  and worker on SQLite: lifecycle and repository events under the
  trusted tenant, unknown/unsupported ignored, permanent vs transient
  failure, backoff and attempt exhaustion, stale-lease recovery,
  exception isolation, graceful shutdown. PostgreSQL claim behavior
  is not claimed here.
- `backend/tests/integration/test_github_webhook_processing.py` — real
  PostgreSQL only: disjoint concurrent claims under `SKIP LOCKED`,
  JSONB round-trip, full lifecycle. Skips when no test database is
  configured.
- `backend/tests/unit/test_pull_request_webhooks.py` — PR actions
  (opened/synchronize/reopened/closed), unsupported actions, invalid
  payloads, missing installation/repository, inactive repository,
  ownership conflicts, cross-tenant protection, duplicate deliveries,
  repeated synchronize, stale-lease recovery, and retry then success.
- `backend/tests/integration/test_pull_request_webhooks.py` — real
  PostgreSQL only: JSONB payload, unique constraints, check
  constraints, and the tenant composite foreign key. Skips when no
  test database is configured.
- `backend/tests/unit/test_pull_request_files.py` — Task 3 client
  parsing, pagination, large-PR cap, missing patches, rate limit and
  auth errors, worker ingestion, idempotency, sync state
  (complete/partial/truncated/pending), retry then success, stale
  recovery, tenant isolation. Uses mocked GitHub responses.
- `backend/tests/integration/test_pull_request_files.py` — real
  PostgreSQL only: file persistence, duplicate sync idempotency,
  unique (PR, filename) and status/count check constraints, tenant
  composite foreign key. Skips when no test database is configured.
- `backend/tests/unit/test_ai_providers.py` — Task 4 provider
  abstraction: OpenAI-compatible and Anthropic shapes, retry,
  rate-limit and auth mapping, config fail-closed, JSON parsing.
  Uses `httpx.MockTransport`; no paid API.
- `backend/tests/unit/test_ai_validation.py` — Task 4 structured
  output validation and prompt safety: bad findings dropped,
  unreviewed-file findings dropped, duplicates collapsed, hostile
  diff content kept inside the untrusted data block, large-PR caps
  reported as skipped counts.
- `backend/tests/unit/test_pull_request_reviews.py` — Task 4 review
  orchestration on SQLite with a fake provider: persistence,
  duplicate prevention, SHA versioning, tenant mismatch, provider
  failure mapping, invalid JSON, prompt-injection containment.
- `backend/tests/unit/test_github_review_publishing.py` — Task 5 diff
  mapping, summary escaping, publishing service with fake GitHub
  client (happy path, stale/closed, 422 summary-only retry,
  transient reconciliation without re-POST, rate limit, auth,
  attempt exhaustion, lease reclaim).
- `backend/tests/integration/test_github_review_publishing.py` — real
  PostgreSQL only: concurrent SKIP LOCKED claims, lease reclaim,
  tenant composite FK rejection.
- `backend/tests/integration/test_pull_request_reviews.py` — real
  PostgreSQL only: review and finding persistence, unique
  (PR, SHA, prompt version), severity check constraint, tenant
  composite foreign keys. Uses a fake provider; no paid API.

## Known limits

- Handled events: `installation`, `installation_repositories`, and
  `pull_request` (opened/synchronize/reopened/closed). Everything
  else is stored and then marked `ignored`; future handlers plug into
  the dispatcher without changing persistence, claiming, or retry
  behavior.
- AI reviews run only when `AI_REVIEW_ENABLED=true` and a provider
  is configured (`AI_PROVIDER` + `AI_MODEL` + `AI_API_KEY`). GitHub
  review publishing is off by default (Task 5 section above).
- No read API for receipts yet (by design: ingestion only), and no
  metrics beyond the existing application metrics and structured logs.
- There is no lint configuration in this repository (no ruff/flake8
  config or dependency), so checks used are pytest and `compileall`
  plus Alembic heads/offline SQL generation. A live
  `alembic upgrade head` still needs a reachable PostgreSQL.

## Migration status

Single head `a1b2c3d4e5f6` (Task 5) above `f9015c77d9c3`. Verified on
fresh PostgreSQL `codescope_task5_fresh`: upgrade to head,
downgrade -1, upgrade again. Prior chain `f9015c77d9c3` on top of
`83dc7ff2e7d8`, then `0ffbf9ba4f49`, `a720e96e8053` and `ba908f86b954`.
Run `alembic upgrade head` against your database before relying on
persistence or worker claiming in production.
