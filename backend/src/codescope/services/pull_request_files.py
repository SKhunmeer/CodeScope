"""Pull request file ingestion service (Task 3).

Fetches PR details and changed files from GitHub with the existing
installation token service and client, then persists file rows for one
pull request. Rules that keep this safe and idempotent:

- Only trusted rows drive the fetch: the installation must exist and
  the repository must belong to that installation and organization.
  Payload names are never identity proof (same rule as Task 2).
- The full paginated file listing must succeed before any file write.
  A failure on any page aborts with no file writes; the worker retry
  machinery then handles it. Partial data is never stored as complete.
- Upserts key on (pull_request_id, filename). Files missing from a
  complete listing are deleted (force-push removed them), so repeated
  synchronization converges to GitHub's current state.
- Sync state is recorded on the PR row: `complete` when all files were
  stored, `truncated` when GitHub's cap cut the listing short, and
  `partial` when some stored files lack patches. Nothing is silently
  truncated: `files_expected_total` keeps GitHub's reported count.
- `closed` events do not fetch files: metadata only (Task 2). A closed
  PR that was never synced stays `pending` files; a later reopened or
  synchronize event triggers ingestion. Out-of-order events are safe
  because synchronization is a full refresh keyed by PR identity, and
  a stale head SHA never blocks a newer fetch.

No diff body fetch, no AI review, no comments. The caller (worker via
dispatcher) owns the transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.infrastructure.database.models import PullRequest, PullRequestFile, Repository
from codescope.integrations.github.api_client import GitHubInstallationClient
from codescope.infrastructure.database.models.pull_request import (
    STATE_CLOSED,
    SYNC_COMPLETE,
    SYNC_PARTIAL,
    SYNC_PENDING,
    SYNC_TRUNCATED,
)
from codescope.observability.logging import get_logger
from codescope.services import tenant_repos
from codescope.services.pull_request_webhooks import REPO_ACTIVE
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    UnknownInstallationError,
    UnknownRepositoryError,
)

logger = get_logger(__name__)

# Actions that trigger file ingestion. `closed` is metadata-only.
INGEST_ACTIONS = frozenset({"opened", "synchronize", "reopened"})

_KNOWN_STATUSES = frozenset({"added", "modified", "removed", "renamed"})
_MAX_PATCH_LENGTH = 1_000_000


@dataclass(slots=True)
class PullRequestFilesSyncReport:
    pull_request_id: uuid.UUID
    head_sha: str
    files_stored: int = 0
    files_created: int = 0
    files_updated: int = 0
    files_deleted: int = 0
    patches_missing: int = 0
    truncated: bool = False
    expected_total: int | None = None
    skipped: bool = False


class PullRequestFilesSyncService:
    """Fetch and persist changed files for one pull request."""

    def __init__(
        self,
        token_service: object,
        *,
        client_factory: Callable[[str], GitHubInstallationClient] | None = None,
    ) -> None:
        self._token_service = token_service
        self._client_factory = client_factory

    async def _client_for(self, github_installation_id: int) -> GitHubInstallationClient:
        access = await self._token_service.get_installation_access_token(github_installation_id)  # type: ignore[attr-defined]
        if self._client_factory is not None:
            return self._client_factory(access.token)
        settings = self._token_service._settings  # type: ignore[attr-defined]  # noqa: SLF001
        return GitHubInstallationClient(
            installation_token=access.token,
            api_base_url=settings.github_api_base_url,
            api_version=settings.github_api_version,
        )

    async def sync_pull_request_files(
        self,
        session: AsyncSession,
        *,
        pull_request: PullRequest,
        github_installation_id: int,
        action: str,
    ) -> PullRequestFilesSyncReport:
        """Fetch files from GitHub and upsert them. Caller commits.

        Raises the typed processing errors for missing rows and lets
        GitHub errors propagate to the dispatcher for mapping.
        """
        report = PullRequestFilesSyncReport(
            pull_request_id=pull_request.id, head_sha=pull_request.head_sha
        )

        if action == "closed" or pull_request.state == STATE_CLOSED:
            # Metadata already recorded by Task 2. Do not fetch files
            # for a closed PR; a reopened event will ingest later.
            report.skipped = True
            return report

        installation = await tenant_repos.get_installation_by_github_id(
            session, github_installation_id=github_installation_id
        )
        if installation is None:
            raise UnknownInstallationError("unknown_installation")
        if installation.organization_id != pull_request.organization_id:
            raise PermanentProcessingError("pull_request_tenant_mismatch")

        repository = await session.get(Repository, pull_request.repository_id)
        if repository is None:
            raise UnknownRepositoryError("unknown_repository")
        if (
            repository.organization_id != pull_request.organization_id
            or repository.github_installation_id != installation.id
        ):
            raise PermanentProcessingError("repository_ownership_conflict")
        if repository.repository_status != REPO_ACTIVE:
            raise UnknownRepositoryError("repository_inactive")

        client = await self._client_for(installation.github_installation_id)
        try:
            details = await client.get_pull_request(
                repository.full_name, pull_request.github_pr_number
            )
            expected_total = details_expected_total(details)
            files_result = await client.list_pull_request_files(
                repository.full_name,
                pull_request.github_pr_number,
                expected_total=expected_total,
            )
        finally:
            await client.aclose()

        # Full listing succeeded (or was explicitly truncated by the
        # client cap). Reconciliation writes start only now.
        if details.github_pr_id != pull_request.github_pr_id:
            raise PermanentProcessingError("pull_request_identity_mismatch")

        now = datetime.now(UTC)
        # GitHub is the source of truth for the head at fetch time; the
        # webhook SHA stays on the PR only if the fetch failed to
        # return one (the client requires it, so this is defensive).
        head_sha = details.head_sha or pull_request.head_sha
        report.head_sha = head_sha
        report.truncated = files_result.truncated
        report.expected_total = files_result.expected_total

        existing_rows = list(
            (
                await session.execute(
                    select(PullRequestFile).where(
                        PullRequestFile.pull_request_id == pull_request.id
                    )
                )
            ).scalars().all()
        )
        existing_by_path = {r.filename: r for r in existing_rows}
        seen_paths: set[str] = set()

        for item in files_result.files:
            seen_paths.add(item.filename)
            status = item.status if item.status in _KNOWN_STATUSES else "modified"
            patch = item.patch[:_MAX_PATCH_LENGTH] if item.patch else None
            patch_missing = patch is None
            if patch_missing:
                report.patches_missing += 1
            existing = existing_by_path.get(item.filename)
            if existing is None:
                session.add(
                    PullRequestFile(
                        pull_request_id=pull_request.id,
                        organization_id=pull_request.organization_id,
                        filename=item.filename,
                        previous_filename=item.previous_filename,
                        status=status,
                        additions=item.additions,
                        deletions=item.deletions,
                        changes=item.changes,
                        patch=patch,
                        patch_missing=patch_missing,
                        blob_sha=None,
                        commit_sha=head_sha,
                        synced_at=now,
                    )
                )
                report.files_created += 1
            else:
                existing.previous_filename = item.previous_filename
                existing.status = status
                existing.additions = item.additions
                existing.deletions = item.deletions
                existing.changes = item.changes
                existing.patch = patch
                existing.patch_missing = patch_missing
                existing.commit_sha = head_sha
                existing.synced_at = now
                report.files_updated += 1

        # Delete files GitHub no longer reports (force-push), but only
        # from a complete listing. A truncated listing must not delete
        # rows it never saw.
        if not files_result.truncated:
            stale = [r for r in existing_rows if r.filename not in seen_paths]
            if stale:
                await session.execute(
                    delete(PullRequestFile).where(
                        PullRequestFile.pull_request_id == pull_request.id,
                        PullRequestFile.filename.in_([r.filename for r in stale]),
                    )
                )
                report.files_deleted = len(stale)

        await session.flush()
        stored_rows = list(
            (
                await session.execute(
                    select(PullRequestFile).where(
                        PullRequestFile.pull_request_id == pull_request.id
                    )
                )
            ).scalars().all()
        )
        report.files_stored = len(stored_rows)

        if files_result.truncated:
            pull_request.files_sync_state = SYNC_TRUNCATED
        elif any(r.patch_missing for r in stored_rows):
            pull_request.files_sync_state = SYNC_PARTIAL
        else:
            pull_request.files_sync_state = SYNC_COMPLETE
        pull_request.files_synced_at = now
        pull_request.files_synced_head_sha = head_sha
        pull_request.files_expected_total = files_result.expected_total
        pull_request.files_stored_count = len(stored_rows)
        # The PR head SHA stays as the webhook recorded it: the webhook
        # that triggered this sync is newer than the fetch by definition
        # (GitHub may lag). File rows carry the fetched head in
        # commit_sha, so no information is lost.
        await session.flush()

        logger.info(
            "github.pull_request_files_synced",
            github_pr_number=pull_request.github_pr_number,
            action=action,
            files_stored=report.files_stored,
            files_created=report.files_created,
            files_updated=report.files_updated,
            files_deleted=report.files_deleted,
            patches_missing=report.patches_missing,
            truncated=report.truncated,
            sync_state=pull_request.files_sync_state,
        )
        return report


def details_expected_total(details: object) -> int | None:
    """PR details carry no changed_files count in our client dataclass.

    The files endpoint result sets `expected_total` from the caller's
    knowledge; without a details count we pass None and rely on the
    endpoint cap flag in the client.
    """
    return getattr(details, "changed_files", None)


__all__ = [
    "INGEST_ACTIONS",
    "PullRequestFilesSyncReport",
    "PullRequestFilesSyncService",
]
