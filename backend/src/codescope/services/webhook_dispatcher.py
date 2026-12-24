"""GitHub webhook event dispatcher (Task 3.4).

Translates a claimed receipt into calls on the existing Task 3.2
services. This module owns no business rules of its own:

- Installation lifecycle actions call ``GitHubInstallationService``
  (suspend/unsuspend/delete/record updated).
- ``installation_repositories`` (added/removed) calls
  ``RepositorySyncService`` for a full reconciliation against GitHub;
  the payload lists are validated for shape but GitHub remains the
  source of truth, exactly like the Task 3.2 sync rules.
- ``pull_request`` (opened/synchronize/reopened/closed) persists PR
  state through ``PullRequestWebhookService`` under the trusted
  installation and repository rows. Opened, synchronize, and reopened
  events then ingest the PR files through
  ``PullRequestFilesSyncService`` in the same transaction (Task 3);
  closed events stay metadata-only.
- ``installation.created`` never associates an installation: association
  requires an authorized tenant context (Task 3.2 rule). When a trusted
  row already exists the account fields are refreshed; otherwise the
  event is ignored (``installation_not_associated``).

Tenant safety: the organization is taken only from the trusted
``github_installations`` row resolved by GitHub installation ID
(``tenant_repos.get_installation_by_github_id``). Payload fields such as
account login are data, never identity proof.

Outcomes: handlers return ``DispatchOutcome`` for completed/ignored, or
raise the typed errors in ``webhook_processing_errors``. GitHub/service
exceptions are mapped here to permanent vs transient; the worker owns
receipt status transitions and retry scheduling.

Future events (push etc.) register one handler each in
``WebhookDispatcher._handlers`` / the dispatch table below; persistence,
claiming, and retry behavior do not change.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAppError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
)
from codescope.infrastructure.database.models import GitHubInstallation
from codescope.observability.logging import get_logger
from codescope.services import tenant_repos
from codescope.services.github_installations import GitHubInstallationService
from codescope.services.github_repo_sync import RepositorySyncService
from codescope.services.github_sync_errors import (
    InstallationIdentityMismatchError,
    InstallationNotActiveError,
    InstallationNotFoundForLifecycleError,
    RepositoryOwnershipConflictError,
)
from codescope.services.github_webhook_ingestion import extract_github_installation_id
from codescope.services.pull_request_files import INGEST_ACTIONS, PullRequestFilesSyncService
from codescope.services.pull_request_reviews import PullRequestReviewService
from codescope.services.pull_request_webhooks import PullRequestWebhookService
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    TransientProcessingError,
    UnknownInstallationError,
    UnknownRepositoryError,
    UnsupportedEventError,
)
from codescope.services.webhook_receipt_store import ClaimedReceipt

logger = get_logger(__name__)

COMPLETED = "completed"
IGNORED = "ignored"


@dataclass(frozen=True, slots=True)
class DispatchOutcome:
    kind: str  # COMPLETED or IGNORED
    reason: str = ""


class WebhookDispatcher:
    """Dispatch claimed receipts to existing GitHub services."""

    def __init__(
        self,
        token_service: Any,
        *,
        lifecycle_service: GitHubInstallationService | None = None,
        sync_service: RepositorySyncService | None = None,
        pr_service: PullRequestWebhookService | None = None,
        pr_files_service: PullRequestFilesSyncService | None = None,
        pr_review_service: PullRequestReviewService | None = None,
        publishing_enabled: bool = False,
        publishing_max_attempts: int = 5,
        index_queue_enabled: bool = False,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._lifecycle = lifecycle_service or GitHubInstallationService(
            token_service, client_factory=client_factory
        )
        self._sync = sync_service or RepositorySyncService(
            token_service, self._lifecycle, client_factory=client_factory
        )
        self._pr = pr_service or PullRequestWebhookService()
        self._pr_files = pr_files_service or PullRequestFilesSyncService(
            token_service, client_factory=client_factory
        )
        self._pr_reviews = pr_review_service  # None = AI review disabled
        self._publishing_enabled = publishing_enabled
        self._publishing_max_attempts = publishing_max_attempts
        self._index_queue_enabled = index_queue_enabled

    async def aclose(self) -> None:
        """Close external clients owned by dispatched services during shutdown."""
        if self._pr_reviews is not None and hasattr(self._pr_reviews, "aclose"):
            await self._pr_reviews.aclose()

    # -- payload helpers ------------------------------------------------- #

    @staticmethod
    def _action(payload: dict[str, Any]) -> str | None:
        action = payload.get("action")
        return action if isinstance(action, str) and action else None

    @staticmethod
    def _installation_block(payload: dict[str, Any]) -> dict[str, Any]:
        block = payload.get("installation")
        if not isinstance(block, dict):
            raise PermanentProcessingError("malformed_installation_payload")
        return block

    @staticmethod
    def _account_fields(installation: dict[str, Any]) -> tuple[str | None, str | None]:
        account = installation.get("account")
        if not isinstance(account, dict):
            return None, None
        login = account.get("login")
        acct_type = account.get("type")
        return (
            login if isinstance(login, str) and login else None,
            acct_type if isinstance(acct_type, str) and acct_type else None,
        )

    def _github_installation_id(self, receipt: ClaimedReceipt) -> int:
        gid = receipt.github_installation_id or extract_github_installation_id(receipt.payload)
        if gid is None or gid <= 0:
            raise PermanentProcessingError("missing_installation_id")
        return gid

    async def _resolve_installation(
        self, session: AsyncSession, github_installation_id: int
    ) -> GitHubInstallation:
        """Trusted-row resolution only; never payload-derived identity."""
        row = await tenant_repos.get_installation_by_github_id(
            session, github_installation_id=github_installation_id
        )
        if row is None:
            raise UnknownInstallationError("unknown_installation")
        return row

    # -- installation events --------------------------------------------- #

    async def _handle_installation(self, session: AsyncSession, receipt: ClaimedReceipt, action: str | None) -> DispatchOutcome:
        gid = self._github_installation_id(receipt)
        payload = receipt.payload
        installation = self._installation_block(payload)
        login, acct_type = self._account_fields(installation)

        if action == "created":
            # Never associate from a webhook (Task 3.2 rule). Refresh an
            # existing trusted row; otherwise ignore.
            row = await tenant_repos.get_installation_by_github_id(
                session, github_installation_id=gid
            )
            if row is None:
                raise UnknownInstallationError("installation_not_associated")
            suspended = True if installation.get("suspended_by") else None
            await self._lifecycle.record_installation_updated(
                session,
                github_installation_id=gid,
                account_login=login,
                account_type=acct_type,
                suspended=suspended,
            )
            return DispatchOutcome(COMPLETED, "installation_created_recorded")
        if action == "deleted":
            row = await self._lifecycle.delete_installation(session, github_installation_id=gid)
            if self._index_queue_enabled:
                from codescope.services.repository_index_queue import purge_installation_indexes

                await purge_installation_indexes(
                    session,
                    organization_id=row.organization_id,
                    installation_row_id=row.id,
                )
            return DispatchOutcome(COMPLETED, "installation_deleted")
        if action == "suspend":
            row = await self._lifecycle.suspend_installation(session, github_installation_id=gid)
            if self._index_queue_enabled:
                from codescope.services.repository_index_queue import purge_installation_indexes

                await purge_installation_indexes(
                    session,
                    organization_id=row.organization_id,
                    installation_row_id=row.id,
                )
            return DispatchOutcome(COMPLETED, "installation_suspended")
        if action == "unsuspend":
            row = await self._lifecycle.unsuspend_installation(session, github_installation_id=gid)
            if self._index_queue_enabled:
                await self._enqueue_installation_repositories(
                    session, organization_id=row.organization_id, installation_row_id=row.id
                )
            return DispatchOutcome(COMPLETED, "installation_unsuspended")
        if action == "new_permissions_accepted":
            await self._lifecycle.record_installation_updated(
                session, github_installation_id=gid, account_login=login, account_type=acct_type
            )
            return DispatchOutcome(COMPLETED, "installation_permissions_updated")
        raise UnsupportedEventError(f"unsupported_installation_action:{action or 'none'}")

    # -- installation repository events ----------------------------------- #

    async def _handle_installation_repositories(self, session: AsyncSession, receipt: ClaimedReceipt, action: str | None) -> DispatchOutcome:
        if action not in {"added", "removed"}:
            raise UnsupportedEventError(f"unsupported_installation_repositories_action:{action or 'none'}")
        list_key = "repositories_added" if action == "added" else "repositories_removed"
        if not isinstance(receipt.payload.get(list_key), list):
            raise PermanentProcessingError("malformed_repositories_payload")
        # Full reconciliation against GitHub (Task 3.2 rules); org and
        # installation row come only from the trusted installation row.
        row = await self._resolve_installation(session, self._github_installation_id(receipt))
        report = await self._sync.sync_installation_repositories(
            session, organization_id=row.organization_id, installation_row_id=row.id
        )
        if self._index_queue_enabled:
            await self._enqueue_installation_repositories(
                session, organization_id=row.organization_id, installation_row_id=row.id
            )
            from codescope.services.repository_index_queue import purge_repository_indexes

            await purge_repository_indexes(
                session,
                organization_id=row.organization_id,
                repository_ids=report.deactivated_ids,
            )
        return DispatchOutcome(COMPLETED, f"repositories_{action}_synced")

    async def _handle_push(self, session: AsyncSession, receipt: ClaimedReceipt) -> DispatchOutcome:
        """Queue indexing for the pushed default branch of a known repository."""
        from sqlalchemy import select as _select

        from codescope.infrastructure.database.models import Repository
        from codescope.services.repository_index_queue import (
            IndexQueueError,
            enqueue_repository_index,
        )

        row = await self._resolve_installation(session, self._github_installation_id(receipt))
        block = receipt.payload.get("repository")
        full_name = block.get("full_name") if isinstance(block, dict) else None
        if not isinstance(full_name, str) or not full_name:
            raise PermanentProcessingError("malformed_push_payload")
        repo = (
            await session.execute(
                _select(Repository).where(
                    Repository.organization_id == row.organization_id,
                    Repository.github_installation_id == row.id,
                    Repository.full_name == full_name,
                    Repository.repository_status == "active",
                )
            )
        ).scalar_one_or_none()
        if repo is None:
            raise UnknownRepositoryError("push_unknown_repository")
        try:
            await enqueue_repository_index(
                session, organization_id=row.organization_id, repository_id=repo.id
            )
        except IndexQueueError as exc:
            raise PermanentProcessingError(f"index_enqueue_{exc.reason}") from exc
        return DispatchOutcome(COMPLETED, "push_index_queued")

    # -- repository indexing triggers ------------------------------------- #

    async def _enqueue_installation_repositories(
        self, session: AsyncSession, *, organization_id: Any, installation_row_id: Any
    ) -> None:
        """Queue all active repositories of an installation (Task 11).

        Enqueue is idempotent and never disturbs a live index lease. Indexing
        runs in the separate index worker; this handler stays short.
        """
        from sqlalchemy import select as _select

        from codescope.infrastructure.database.models import Repository
        from codescope.services.repository_index_queue import (
            IndexQueueError,
            enqueue_repository_index,
        )

        rows = list(
            (
                await session.execute(
                    _select(Repository).where(
                        Repository.organization_id == organization_id,
                        Repository.github_installation_id == installation_row_id,
                        Repository.repository_status == "active",
                    )
                )
            ).scalars().all()
        )
        for repo in rows:
            try:
                await enqueue_repository_index(
                    session,
                    organization_id=organization_id,
                    repository_id=repo.id,
                )
            except IndexQueueError as exc:
                raise PermanentProcessingError(f"index_enqueue_{exc.reason}") from exc

    # -- pull request events ---------------------------------------------- #

    async def _handle_pull_request(self, session: AsyncSession, receipt: ClaimedReceipt, action: str | None) -> DispatchOutcome:
        # Unsupported actions raise UnsupportedEventError inside the
        # service before any database read, so they are ignored.
        gid = self._github_installation_id(receipt)
        pull_request = await self._pr.handle_pull_request_event(
            session,
            payload=receipt.payload,
            action=action,
            github_installation_id=gid,
            delivery_id=receipt.github_delivery_id,
        )
        # Task 3: ingest files for opened/synchronize/reopened in the
        # same transaction. Closed PRs stay metadata-only. A GitHub
        # failure here rolls back the whole attempt and the worker
        # retry machinery handles it; no partial file state is kept.
        if action in INGEST_ACTIONS:
            await self._pr_files.sync_pull_request_files(
                session,
                pull_request=pull_request,
                github_installation_id=gid,
                action=action or "",
            )
        # Task 4: AI review runs here, inside the worker transaction,
        # never in the webhook HTTP handler. Disabled unless a review
        # service was wired in (settings-gated in the worker entry
        # point). Closed PRs stay metadata-only. A provider failure
        # raises the typed transient/permanent errors and the worker
        # retry machinery handles it; no half-saved findings survive.
        if action in INGEST_ACTIONS and self._pr_reviews is not None:
            outcome_review = await self._pr_reviews.review_pull_request(
                session,
                pull_request=pull_request,
                organization_id=pull_request.organization_id,
            )
            if self._publishing_enabled and outcome_review.review.review_status == "completed":
                from codescope.services.github_review_publishing import ensure_publication

                await ensure_publication(
                    session, review=outcome_review.review, max_attempts=self._publishing_max_attempts
                )
        elif action in INGEST_ACTIONS and self._publishing_enabled:
            # Reviews disabled but publishing enabled: create intent from
            # an existing completed review for this head if present.
            from sqlalchemy import select as _select

            from codescope.infrastructure.database.models import PullRequestReview
            from codescope.services.github_review_publishing import ensure_publication

            existing_review = (
                await session.execute(
                    _select(PullRequestReview).where(
                        PullRequestReview.pull_request_id == pull_request.id,
                        PullRequestReview.reviewed_commit_sha == pull_request.head_sha,
                        PullRequestReview.review_status == "completed",
                    )
                )
            ).scalar_one_or_none()
            if existing_review is not None:
                await ensure_publication(
                    session, review=existing_review, max_attempts=self._publishing_max_attempts
                )
        return DispatchOutcome(COMPLETED, f"pull_request_{action or 'none'}")

    # -- entry point ------------------------------------------------------- #

    async def dispatch(self, session: AsyncSession, receipt: ClaimedReceipt) -> DispatchOutcome:
        """Run the business operation for one claimed receipt.

        Business writes are flushed by the underlying services; the
        caller (worker) commits or rolls back the whole attempt.
        """
        event = receipt.event_type
        action = self._action(receipt.payload)
        try:
            if event == "installation":
                return await self._handle_installation(session, receipt, action)
            if event == "installation_repositories":
                return await self._handle_installation_repositories(session, receipt, action)
            if event == "pull_request":
                return await self._handle_pull_request(session, receipt, action)
            if event == "push" and self._index_queue_enabled:
                return await self._handle_push(session, receipt)
            # Everything else (ping, push, ...) has no handler yet.
            # Prepared for future handlers, ignored for now.
            raise UnsupportedEventError(f"unsupported_event:{event}")
        except (UnsupportedEventError, UnknownInstallationError, UnknownRepositoryError, PermanentProcessingError, TransientProcessingError):
            raise
        except InstallationNotFoundForLifecycleError as exc:
            raise UnknownInstallationError("unknown_installation") from exc
        except RepositoryOwnershipConflictError as exc:
            raise PermanentProcessingError("repository_ownership_conflict") from exc
        except InstallationNotActiveError as exc:
            raise PermanentProcessingError("installation_not_active") from exc
        except InstallationIdentityMismatchError as exc:
            raise PermanentProcessingError("installation_identity_mismatch") from exc
        except GitHubRateLimitError as exc:
            raise TransientProcessingError(
                "github_rate_limited", retry_after_seconds=exc.retry_after_seconds
            ) from exc
        except GitHubTransientError as exc:
            raise TransientProcessingError("github_transient_error") from exc
        except (GitHubAuthError, GitHubAppConfigError, GitHubInstallationNotFoundError) as exc:
            # Includes GitHubAppError config/auth/not-found families.
            raise PermanentProcessingError("github_permanent_error") from exc
        except PermissionError as exc:
            raise PermanentProcessingError("permission_denied") from exc
        except (OperationalError, InterfaceError) as exc:
            raise TransientProcessingError("database_unavailable") from exc
        except SQLAlchemyError as exc:
            raise TransientProcessingError("database_error") from exc


__all__ = ["COMPLETED", "IGNORED", "DispatchOutcome", "WebhookDispatcher"]
