"""GitHub pull_request webhook handling (Task 2).

Stores and updates pull request rows from ``pull_request`` webhook
events. This module owns persistence only; the dispatcher maps event
actions to it. No diff fetching, no AI review, no comment publishing.

Supported actions: ``opened``, ``synchronize``, ``reopened``,
``closed``. Any other action is unsupported and must be handled by the
caller as ignored (never a crash). State rules:

- ``opened`` created the row as open, or refreshes an existing row.
- ``synchronize`` refreshes an existing open row (new head SHA).
- ``reopened`` sets state back to open and clears closed/merged times.
- ``closed`` sets state closed and records merged state from the payload.

Tenant safety: the organization is resolved only from the trusted
installation row and the repository must belong to that installation
and organization (checked in SQL and by the composite foreign key).
Payload account or repository names are data, never identity proof.

Idempotency: receipts already deduplicate by delivery ID. Repeated
deliveries of the same event and repeated ``synchronize`` events upsert
one row keyed by the GitHub PR node ID; a missing row is created so an
out-of-order event cannot crash processing.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.infrastructure.database.models import PullRequest, Repository
from codescope.infrastructure.database.models.pull_request import STATE_CLOSED, STATE_OPEN
from codescope.observability.logging import get_logger
from codescope.services import tenant_repos
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    UnknownInstallationError,
    UnknownRepositoryError,
    UnsupportedEventError,
)

logger = get_logger(__name__)

SUPPORTED_ACTIONS = frozenset({"opened", "synchronize", "reopened", "closed"})
REPO_ACTIVE = "active"

_MAX_TITLE_LENGTH = 1024
_MAX_BODY_LENGTH = 65000
_MAX_BRANCH_LENGTH = 512
_MAX_SHA_LENGTH = 64
_MAX_LOGIN_LENGTH = 255
_MAX_URL_LENGTH = 1024
_MAX_PR_ID_LENGTH = 255


def _parse_github_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _str_block(payload: dict[str, Any], key: str) -> dict[str, Any]:
    block = payload.get(key)
    if not isinstance(block, dict):
        raise PermanentProcessingError(f"malformed_pull_request_{key}")
    return block


def _required_str(block: dict[str, Any], key: str, *, max_length: int, reason: str) -> str:
    value = block.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PermanentProcessingError(reason)
    return value.strip()[:max_length]


def _optional_str(value: Any, *, max_length: int) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:max_length]


class PullRequestWebhookService:
    """Persist pull request state from webhook payloads. Caller commits."""

    async def handle_pull_request_event(
        self,
        session: AsyncSession,
        *,
        payload: dict[str, Any],
        action: str | None,
        github_installation_id: int,
        delivery_id: str,
    ) -> PullRequest:
        if action not in SUPPORTED_ACTIONS:
            raise UnsupportedEventError(f"unsupported_pull_request_action:{action or 'none'}")

        installation = await tenant_repos.get_installation_by_github_id(
            session, github_installation_id=github_installation_id
        )
        if installation is None:
            raise UnknownInstallationError("unknown_installation")

        pr_block = _str_block(payload, "pull_request")
        repo_block = _str_block(payload, "repository")

        github_repo_id = repo_block.get("id")
        if not isinstance(github_repo_id, int) or github_repo_id <= 0:
            raise PermanentProcessingError("missing_repository_id")

        repository = await tenant_repos.get_repository_by_github_id(
            session, github_repository_id=github_repo_id
        )
        if repository is None:
            # Repository never synced (or removed). Ignore the event;
            # a later installation_repositories sync may add it.
            raise UnknownRepositoryError("unknown_repository")
        if (
            repository.organization_id != installation.organization_id
            or repository.github_installation_id != installation.id
        ):
            raise PermanentProcessingError("repository_ownership_conflict")
        if repository.repository_status != REPO_ACTIVE:
            raise UnknownRepositoryError("repository_inactive")

        fields = self._extract_fields(pr_block, action)

        stmt = select(PullRequest).where(
            PullRequest.github_pr_id == fields["github_pr_id"]
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()

        if existing is None:
            # Check the (repository, number) identity too, in case the
            # node ID shape ever differs; never duplicate a PR row.
            stmt = select(PullRequest).where(
                PullRequest.repository_id == repository.id,
                PullRequest.github_pr_number == fields["github_pr_number"],
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()
            if existing is not None and existing.github_pr_id != fields["github_pr_id"]:
                # Same number, different node ID: treat as conflict, do
                # not silently overwrite another PR's identity.
                raise PermanentProcessingError("pull_request_identity_conflict")

        if existing is None:
            row = PullRequest(
                organization_id=repository.organization_id,
                repository_id=repository.id,
                github_pr_id=fields["github_pr_id"],
                github_pr_number=fields["github_pr_number"],
                title=fields["title"],
                body=fields["body"],
                state=fields["state"],
                merged=fields["merged"],
                draft=fields["draft"],
                head_branch=fields["head_branch"],
                base_branch=fields["base_branch"],
                head_sha=fields["head_sha"],
                base_sha=fields["base_sha"],
                author_login=fields["author_login"],
                author_github_id=fields["author_github_id"],
                html_url=fields["html_url"],
                payload=dict(pr_block),
                last_delivery_id=delivery_id,
                github_created_at=fields["github_created_at"],
                github_updated_at=fields["github_updated_at"],
                github_closed_at=fields["github_closed_at"],
                github_merged_at=fields["github_merged_at"],
            )
            session.add(row)
            await session.flush()
            logger.info(
                "github.pull_request_created",
                github_pr_number=fields["github_pr_number"],
                action=action,
            )
            return row

        # Tenant guard on update too: the stored row must match the
        # resolved repository and organization.
        if (
            existing.repository_id != repository.id
            or existing.organization_id != repository.organization_id
        ):
            raise PermanentProcessingError("pull_request_tenant_mismatch")

        existing.title = fields["title"]
        existing.body = fields["body"]
        existing.state = fields["state"]
        existing.merged = fields["merged"]
        existing.draft = fields["draft"]
        existing.head_branch = fields["head_branch"]
        existing.base_branch = fields["base_branch"]
        existing.head_sha = fields["head_sha"]
        existing.base_sha = fields["base_sha"]
        existing.author_login = fields["author_login"]
        existing.author_github_id = fields["author_github_id"]
        existing.html_url = fields["html_url"]
        existing.payload = dict(pr_block)
        existing.last_delivery_id = delivery_id
        if fields["github_created_at"] is not None:
            existing.github_created_at = fields["github_created_at"]
        if fields["github_updated_at"] is not None:
            existing.github_updated_at = fields["github_updated_at"]
        existing.github_closed_at = fields["github_closed_at"]
        existing.github_merged_at = fields["github_merged_at"]
        await session.flush()
        logger.info(
            "github.pull_request_updated",
            github_pr_number=fields["github_pr_number"],
            action=action,
        )
        return existing

    @staticmethod
    def _extract_fields(pr_block: dict[str, Any], action: str) -> dict[str, Any]:
        github_pr_id = pr_block.get("node_id")
        if not isinstance(github_pr_id, str) or not github_pr_id.strip():
            raise PermanentProcessingError("missing_pull_request_id")
        github_pr_number = pr_block.get("number")
        if not isinstance(github_pr_number, int) or github_pr_number <= 0:
            raise PermanentProcessingError("missing_pull_request_number")
        title = _required_str(
            pr_block, "title", max_length=_MAX_TITLE_LENGTH, reason="missing_pull_request_title"
        )
        head = _str_block(pr_block, "head")
        base = _str_block(pr_block, "base")
        head_branch = _required_str(
            head, "ref", max_length=_MAX_BRANCH_LENGTH, reason="missing_head_branch"
        )
        base_branch = _required_str(
            base, "ref", max_length=_MAX_BRANCH_LENGTH, reason="missing_base_branch"
        )
        head_sha = _required_str(
            head, "sha", max_length=_MAX_SHA_LENGTH, reason="missing_head_sha"
        )

        user = pr_block.get("user")
        author_login: str | None = None
        author_github_id: int | None = None
        if isinstance(user, dict):
            author_login = _optional_str(user.get("login"), max_length=_MAX_LOGIN_LENGTH)
            raw_id = user.get("id")
            author_github_id = raw_id if isinstance(raw_id, int) and raw_id > 0 else None

        body_value = pr_block.get("body")
        body = (
            body_value[:_MAX_BODY_LENGTH]
            if isinstance(body_value, str) and body_value
            else None
        )
        merged = pr_block.get("merged") is True
        draft = pr_block.get("draft") is True

        # State from the action first, payload state as a fallback.
        if action == "closed":
            state = STATE_CLOSED
        elif action in {"opened", "reopened", "synchronize"}:
            state = STATE_OPEN
        else:
            raw_state = pr_block.get("state")
            state = STATE_CLOSED if raw_state == "closed" else STATE_OPEN

        closed_at = _parse_github_datetime(pr_block.get("closed_at"))
        merged_at = _parse_github_datetime(pr_block.get("merged_at"))
        if state == STATE_OPEN:
            closed_at = None
            merged_at = None
            merged = False

        return {
            "github_pr_id": github_pr_id.strip()[:_MAX_PR_ID_LENGTH],
            "github_pr_number": github_pr_number,
            "title": title,
            "body": body,
            "state": state,
            "merged": merged,
            "draft": draft,
            "head_branch": head_branch,
            "base_branch": base_branch,
            "head_sha": head_sha,
            "base_sha": _optional_str(base.get("sha"), max_length=_MAX_SHA_LENGTH),
            "author_login": author_login,
            "author_github_id": author_github_id,
            "html_url": _optional_str(pr_block.get("html_url"), max_length=_MAX_URL_LENGTH),
            "github_created_at": _parse_github_datetime(pr_block.get("created_at")),
            "github_updated_at": _parse_github_datetime(pr_block.get("updated_at")),
            "github_closed_at": closed_at,
            "github_merged_at": merged_at,
        }


__all__ = ["SUPPORTED_ACTIONS", "PullRequestWebhookService"]
