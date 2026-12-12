# GitHub App installation lifecycle and repository sync (Task 3.2)

This document describes the service layer that links a GitHub App
installation to a CodeScope organization and keeps repository records in
step with GitHub. It is a service boundary only. There are no HTTP
endpoints and no webhook handling yet; both are later tasks.

## Components

| Piece | File |
|---|---|
| API client (installation-scoped) | `backend/src/codescope/integrations/github/api_client.py` |
| Installation lifecycle service | `backend/src/codescope/services/github_installations.py` |
| Repository sync service | `backend/src/codescope/services/github_repo_sync.py` |
| Service errors | `backend/src/codescope/services/github_sync_errors.py` |
| Tenant helpers (by-GitHub-ID lookups) | `backend/src/codescope/services/tenant_repos.py` |

The client reuses the Task 3.1 token service for installation tokens.
Tokens are cached in Redis by that service and are never logged.

## Association security rule

An installation is linked to an organization only when all three checks
pass:

1. The caller holds the `install:manage` permission in that organization
   (owner or admin). Members cannot associate installations.
2. An installation token is minted for the stated GitHub installation ID.
   Minting proves our App owns that installation.
3. `GET /installation` with that token returns the same installation ID.

A bare installation ID from a user or a future webhook never creates an
association by itself. If the installation already belongs to another
organization, association fails with `InstallationAlreadyClaimedError`.

**Missing integration (by design):** real dashboard login does not exist
yet, so no HTTP endpoint can call `associate_installation` safely today.
The service accepts a resolved `TenantContext` instead. When login lands,
an endpoint will resolve the context and call this service. Until then,
do not add a route that trusts a raw installation ID.

## Lifecycle states

Stored in `github_installations.installation_status`:

- `active` — created or unsuspended. Sync is allowed.
- `suspended` — GitHub suspended the installation. Sync is refused.
  Cached token is invalidated.
- `deleted` — deleted or revoked. Sync is refused. Cached token is
  invalidated. The row and repository history are kept.

Repeated notices are safe. Updates and unsuspend notices that arrive
late (out of order) never resurrect a `deleted` row. A lifecycle notice
for an installation with no CodeScope row raises
`InstallationNotFoundForLifecycleError`; it never guesses an organization.

## Repository sync rules

- The installation must be `active` and belong to the caller's
  organization. Suspended or deleted installations are refused before
  any GitHub call.
- All pages are fetched first (`per_page=100`, following `total_count`
  and the `Link` header). If any page fails, nothing is written and
  nothing is deactivated.
- Repositories match by global GitHub ID. A repository already recorded
  under another organization or another installation is a hard conflict
  (`RepositoryOwnershipConflictError`); sync refuses instead of taking
  it over.
- New repositories are inserted. Existing rows update name, full name,
  default branch, and privacy (this covers renames and branch changes).
- After a complete listing only: repositories missing from GitHub are
  marked `inactive` (never deleted), and returning repositories become
  active again.
- Re-running sync changes nothing when GitHub state is unchanged.

## Failure handling

- Timeouts, network errors, and GitHub 5xx: retried up to 2 times with
  backoff plus jitter, then raised as `GitHubTransientError`.
- 401/403: `GitHubAuthError`, never retried.
- 404: `GitHubInstallationNotFoundError`, never retried. If GitHub says
  the installation is gone, treat it as deleted at the service layer.
- 429 or 403 with zero remaining quota: `GitHubRateLimitError` with
  `retry_after_seconds` when GitHub sends `Retry-After`. Not retried
  here; the caller (a future worker) decides when to try again.
- Malformed GitHub responses: `GitHubTransientError`, never guessed at.

Services flush but do not commit. The caller owns the transaction, so a
failed commit rolls back the whole reconciliation.

## Schema note

No migration was needed. `installation_status` and `repository_status`
already held the values this task uses (`active`, `suspended`,
`deleted`, `inactive`). Verified: a fresh database upgrades cleanly with
`alembic upgrade head` and `alembic check` reports no drift.

## Known limits

- Cross-process token refresh sharing is best-effort (see the Task 3.1
  cache notes). Suspend/delete invalidation clears this process's Redis
  key, which is shared, so other workers stop using the token on their
  next cache read.
- Webhook-driven lifecycle updates are not implemented. When webhooks
  land, verify the signature first, then call this service.
