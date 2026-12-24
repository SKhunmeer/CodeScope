"""Dashboard read APIs (Task 7).

Every endpoint requires a logged-in user and an active membership in
the target organization. The organization always comes from the
verified memberships; the browser-supplied org id is only checked,
never trusted. All queries filter by organization_id server-side.
Pagination: limit (max 100) + offset on list endpoints.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.api.rate_limit import enforce_rate_limit
from codescope.api.v1.auth import CSRF_COOKIE, CSRF_HEADER, get_current_user, require_org
from codescope.auth.context import Permission, require_permission
from codescope.auth.errors import (
    AuthenticationRequiredError,
    InactiveAccountError,
    MembershipNotFoundError,
)
from codescope.infrastructure.database.engine import get_async_session
from codescope.infrastructure.database.models import (
    GitHubInstallation,
    PullRequest,
    PullRequestReview,
    PullRequestReviewPublication,
    Repository,
    RepositoryIndex,
    ReviewFinding,
    User,
)
from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAppError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
)
from codescope.services.dashboard_auth import csrf_matches
from codescope.services.github_installations import GitHubInstallationService
from codescope.services.github_repo_sync import RepositorySyncService
from codescope.services.github_sync_errors import (
    InstallationAlreadyClaimedError,
    InstallationIdentityMismatchError,
    InstallationNotActiveError,
    InstallationNotFoundForLifecycleError,
    RepositoryOwnershipConflictError,
)
from codescope.services import repository_index_queue as index_queue
from codescope.services.tenant_context import resolve_tenant_context

router = APIRouter(prefix="/api/v1/organizations", tags=["dashboard"])

PENDING_PUB = ("pending", "publishing", "reconciling", "retry")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(limit, 100)), max(0, offset)


async def _count(session: AsyncSession, stmt) -> int:
    return int((await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())


@router.get("/{org_id}/overview")
async def overview(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)

    async def count(model, *conds) -> int:
        stmt = select(func.count()).select_from(model).where(model.organization_id == org_id, *conds)
        return int((await session.execute(stmt)).scalar_one())

    installations = await count(GitHubInstallation)
    repositories = await count(Repository)
    open_prs = await count(PullRequest, PullRequest.state == "open")
    reviews_completed = await count(PullRequestReview, PullRequestReview.review_status == "completed")
    reviews_failed = await count(PullRequestReview, PullRequestReview.review_status == "failed")
    pub_pending = await count(PullRequestReviewPublication, PullRequestReviewPublication.publication_status.in_(PENDING_PUB))
    pub_published = await count(PullRequestReviewPublication, PullRequestReviewPublication.publication_status.in_(("published", "partially_published")))
    pub_failed = await count(PullRequestReviewPublication, PullRequestReviewPublication.publication_status.in_(("failed", "superseded")))
    recent_prs = list(
        (
            await session.execute(
                select(PullRequest)
                .where(PullRequest.organization_id == org_id)
                .order_by(PullRequest.updated_at.desc())
                .limit(10)
            )
        ).scalars().all()
    )
    return {
        "organization_id": str(org_id),
        "installations": installations,
        "repositories": repositories,
        "open_pull_requests": open_prs,
        "reviews_completed": reviews_completed,
        "reviews_failed": reviews_failed,
        "publications_pending": pub_pending,
        "publications_published": pub_published,
        "publications_failed_or_superseded": pub_failed,
        "recent_pull_requests": await _pr_summaries(session, recent_prs),
    }


async def _latest_review_map(session: AsyncSession, pr_ids: list[uuid.UUID]) -> dict[uuid.UUID, PullRequestReview]:
    if not pr_ids:
        return {}
    rows = list(
        (
            await session.execute(
                select(PullRequestReview)
                .where(PullRequestReview.pull_request_id.in_(pr_ids))
                .order_by(PullRequestReview.reviewed_at.desc())
            )
        ).scalars().all()
    )
    out: dict[uuid.UUID, PullRequestReview] = {}
    for r in rows:
        out.setdefault(r.pull_request_id, r)
    return out


async def _publication_map(session: AsyncSession, review_ids: list[uuid.UUID]) -> dict[uuid.UUID, PullRequestReviewPublication]:
    if not review_ids:
        return {}
    rows = list(
        (
            await session.execute(
                select(PullRequestReviewPublication).where(
                    PullRequestReviewPublication.review_id.in_(review_ids)
                )
            )
        ).scalars().all()
    )
    return {r.review_id: r for r in rows}


def _pr_summary(session, pr: PullRequest) -> dict:  # noqa: ARG001 - sync shape helper
    return {
        "id": str(pr.id),
        "github_pr_number": pr.github_pr_number,
        "title": pr.title,
        "state": pr.state,
        "merged": pr.merged,
        "draft": pr.draft,
        "author_login": pr.author_login,
        "head_branch": pr.head_branch,
        "base_branch": pr.base_branch,
        "head_sha": pr.head_sha,
        "html_url": pr.html_url,
        "files_sync_state": pr.files_sync_state,
        "updated_at": _iso(pr.updated_at),
        "review_status": None,
        "publication_status": None,
    }


async def _pr_summaries(session: AsyncSession, prs: list[PullRequest]) -> list[dict]:
    reviews = await _latest_review_map(session, [p.id for p in prs])
    pubs = await _publication_map(session, [r.id for r in reviews.values()])
    out = []
    for pr in prs:
        item = _pr_summary(session, pr)
        review = reviews.get(pr.id)
        if review is not None:
            item["review_status"] = review.review_status
            item["latest_review_id"] = str(review.id)
            pub = pubs.get(review.id)
            if pub is not None:
                item["publication_status"] = pub.publication_status
        out.append(item)
    return out


@router.get("/{org_id}/installations")
async def installations(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    rows = list(
        (
            await session.execute(
                select(GitHubInstallation)
                .where(GitHubInstallation.organization_id == org_id)
                .order_by(GitHubInstallation.account_login)
            )
        ).scalars().all()
    )
    return {
        "items": [
            {
                "id": str(r.id),
                "github_installation_id": r.github_installation_id,
                "account_login": r.account_login,
                "account_type": r.account_type,
                "status": r.installation_status,
            }
            for r in rows
        ]
    }


@router.get("/{org_id}/repositories")
async def repositories(
    org_id: uuid.UUID,
    search: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = 25,
    offset: int = 0,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    limit, offset = _page(limit, offset)
    stmt = select(Repository).where(Repository.organization_id == org_id)
    if status:
        stmt = stmt.where(Repository.repository_status == status)
    if search:
        stmt = stmt.where(Repository.full_name.ilike(f"%{search}%"))
    total = await _count(session, stmt)
    rows = list(
        (await session.execute(stmt.order_by(Repository.full_name).offset(offset).limit(limit))).scalars().all()
    )
    # PR counts per repo (only what the backend stores).
    pr_counts: dict[uuid.UUID, int] = {}
    if rows:
        counted = (
            await session.execute(
                select(PullRequest.repository_id, func.count())
                .where(PullRequest.repository_id.in_([r.id for r in rows]))
                .group_by(PullRequest.repository_id)
            )
        ).all()
        pr_counts = {rid: int(c) for rid, c in counted}
    index_rows = {}
    if rows:
        found_indexes = (
            await session.execute(
                select(RepositoryIndex).where(
                    RepositoryIndex.organization_id == org_id,
                    RepositoryIndex.repository_id.in_([r.id for r in rows]),
                )
            )
        ).scalars().all()
        index_rows = {row.repository_id: row for row in found_indexes}
    return {
        "items": [
            {
                "id": str(r.id),
                "name": r.name,
                "full_name": r.full_name,
                "default_branch": r.default_branch,
                "is_private": r.is_private,
                "status": r.repository_status,
                "pull_request_count": pr_counts.get(r.id, 0),
                "index_status": index_rows[r.id].index_status if r.id in index_rows else None,
                "index_chunk_count": index_rows[r.id].chunk_count if r.id in index_rows else 0,
                "updated_at": _iso(r.updated_at),
            }
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{org_id}/repositories/{repo_id}/pull-requests")
async def repository_pull_requests(
    org_id: uuid.UUID,
    repo_id: uuid.UUID,
    state: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = 25,
    offset: int = 0,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    repo = await session.get(Repository, repo_id)
    if repo is None or repo.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Repository not found")
    limit, offset = _page(limit, offset)
    stmt = select(PullRequest).where(
        PullRequest.organization_id == org_id, PullRequest.repository_id == repo_id
    )
    if state in ("open", "closed"):
        stmt = stmt.where(PullRequest.state == state)
    if search:
        stmt = stmt.where(PullRequest.title.ilike(f"%{search}%"))
    total = await _count(session, stmt)
    rows = list(
        (await session.execute(stmt.order_by(PullRequest.updated_at.desc()).offset(offset).limit(limit))).scalars().all()
    )
    return {
        "repository": {
            "id": str(repo.id), "full_name": repo.full_name, "name": repo.name,
            "default_branch": repo.default_branch, "status": repo.repository_status,
        },
        "items": await _pr_summaries(session, rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{org_id}/pull-requests/{pr_id}")
async def pull_request_detail(
    org_id: uuid.UUID,
    pr_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    pr = await session.get(PullRequest, pr_id)
    if pr is None or pr.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Pull request not found")
    repo = await session.get(Repository, pr.repository_id)
    reviews = list(
        (
            await session.execute(
                select(PullRequestReview)
                .where(PullRequestReview.pull_request_id == pr_id)
                .order_by(PullRequestReview.reviewed_at.desc())
            )
        ).scalars().all()
    )
    pubs = await _publication_map(session, [r.id for r in reviews])
    summary = (await _pr_summaries(session, [pr]))[0]
    summary["body"] = pr.body
    summary["base_sha"] = pr.base_sha
    summary["changed_files_stored"] = pr.files_stored_count
    summary["files_expected_total"] = pr.files_expected_total
    return {
        "pull_request": summary,
        "repository_full_name": repo.full_name if repo else None,
        "reviews": [
            {
                "id": str(r.id),
                "reviewed_commit_sha": r.reviewed_commit_sha,
                "status": r.review_status,
                "provider_name": r.provider_name,
                "model_name": r.model_name,
                "finding_count": r.finding_count,
                "files_reviewed": r.files_reviewed,
                "files_skipped": r.files_skipped,
                "failure_reason": r.failure_reason,
                "reviewed_at": _iso(r.reviewed_at),
                "is_current_head": r.reviewed_commit_sha == pr.head_sha,
                "publication_status": pubs[r.id].publication_status if r.id in pubs else None,
            }
            for r in reviews
        ],
    }


@router.get("/{org_id}/reviews/{review_id}")
async def review_detail(
    org_id: uuid.UUID,
    review_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    review = await session.get(PullRequestReview, review_id)
    if review is None or review.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Review not found")
    pr = await session.get(PullRequest, review.pull_request_id)
    repo = await session.get(Repository, pr.repository_id) if pr else None
    findings = list(
        (
            await session.execute(
                select(ReviewFinding)
                .where(ReviewFinding.review_id == review_id)
                .order_by(ReviewFinding.created_at, ReviewFinding.id)
            )
        ).scalars().all()
    )
    pubs = await _publication_map(session, [review_id])
    pub = pubs.get(review_id)
    return {
        "review": {
            "id": str(review.id),
            "pull_request_id": str(review.pull_request_id),
            "pr_number": pr.github_pr_number if pr else None,
            "repository_full_name": repo.full_name if repo else None,
            "reviewed_commit_sha": review.reviewed_commit_sha,
            "is_current_head": bool(pr and review.reviewed_commit_sha == pr.head_sha),
            "status": review.review_status,
            "provider_name": review.provider_name,
            "model_name": review.model_name,
            "prompt_version": review.prompt_version,
            "rag_enabled": review.rag_enabled,
            "rag_chunk_count": review.rag_chunk_count,
            "rag_sources": review.rag_sources,
            "summary": review.summary,
            "finding_count": review.finding_count,
            "files_reviewed": review.files_reviewed,
            "files_skipped": review.files_skipped,
            "failure_reason": review.failure_reason,
            "reviewed_at": _iso(review.reviewed_at),
        },
        "findings": [
            {
                "id": str(f.id),
                "filename": f.filename,
                "line_start": f.line_start,
                "line_end": f.line_end,
                "severity": f.severity,
                "category": f.category,
                "title": f.title,
                "explanation": f.explanation,
                "evidence": f.evidence,
                "suggested_fix": f.suggested_fix,
                "confidence": f.confidence,
                "status": f.finding_status,
                "inline_status": f.inline_status,
                "inline_reason": f.inline_reason,
            }
            for f in findings
        ],
        "publication": None
        if pub is None
        else {
            "id": str(pub.id),
            "status": pub.publication_status,
            "github_review_id": pub.github_review_id,
            "github_review_url": pub.github_review_url,
            "attempt_count": pub.attempt_count,
            "failure_reason": pub.failure_reason,
            "next_retry_at": _iso(pub.next_retry_at),
            "published_at": _iso(pub.published_at),
        },
    }


@router.get("/{org_id}/publications")
async def publications(
    org_id: uuid.UUID,
    status: str | None = Query(default=None),
    limit: int = 25,
    offset: int = 0,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    limit, offset = _page(limit, offset)
    stmt = select(PullRequestReviewPublication).where(
        PullRequestReviewPublication.organization_id == org_id
    )
    if status:
        stmt = stmt.where(PullRequestReviewPublication.publication_status == status)
    total = await _count(session, stmt)
    rows = list(
        (await session.execute(stmt.order_by(PullRequestReviewPublication.created_at.desc()).offset(offset).limit(limit))).scalars().all()
    )
    prs = {}
    if rows:
        found = (
            await session.execute(select(PullRequest).where(PullRequest.id.in_([r.pull_request_id for r in rows])))
        ).scalars().all()
        prs = {p.id: p for p in found}
    repos = {}
    if rows:
        found_repos = (
            await session.execute(select(Repository).where(Repository.id.in_([r.repository_id for r in rows])))
        ).scalars().all()
        repos = {r.id: r for r in found_repos}
    return {
        "items": [
            {
                "id": str(r.id),
                "review_id": str(r.review_id),
                "pull_request_id": str(r.pull_request_id),
                "pr_number": prs[r.pull_request_id].github_pr_number if r.pull_request_id in prs else None,
                "repository_full_name": repos[r.repository_id].full_name if r.repository_id in repos else None,
                "status": r.publication_status,
                "reviewed_commit_sha": r.reviewed_commit_sha,
                "github_review_id": r.github_review_id,
                "github_review_url": r.github_review_url,
                "attempt_count": r.attempt_count,
                "failure_reason": r.failure_reason,
                "next_retry_at": _iso(r.next_retry_at),
                "published_at": _iso(r.published_at),
            }
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# -- Repository code indexing (Task 12) -----------------------------------


def _index_shape(row: RepositoryIndex | None, repo_id: uuid.UUID) -> dict:
    if row is None:
        return {"repository_id": str(repo_id), "status": None, "index": None}
    return {
        "repository_id": str(repo_id),
        "status": row.index_status,
        "index": {
            "id": str(row.id),
            "status": row.index_status,
            "index_commit_sha": row.index_commit_sha,
            "embedding_model": row.embedding_model,
            "embedding_dimensions": row.embedding_dimensions,
            "file_count": row.file_count,
            "chunk_count": row.chunk_count,
            "attempt_count": row.attempt_count,
            "requested_at": _iso(row.requested_at),
            "started_at": _iso(row.started_at),
            "finished_at": _iso(row.finished_at),
            "last_indexed_at": _iso(row.last_indexed_at),
            "next_retry_at": _iso(row.next_retry_at),
            "last_error": row.last_error,
        },
    }


@router.get("/{org_id}/repositories/{repo_id}/index")
async def repository_index_status(
    org_id: uuid.UUID,
    repo_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    await require_org(session, user.id, org_id)
    repo = await session.get(Repository, repo_id)
    if repo is None or repo.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Repository not found")
    row = (
        await session.execute(
            select(RepositoryIndex).where(
                RepositoryIndex.organization_id == org_id,
                RepositoryIndex.repository_id == repo_id,
            )
        )
    ).scalar_one_or_none()
    return {
        "rag_enabled": bool(request.app.state.settings.rag_enabled),
        **_index_shape(row, repo_id),
    }


@router.post("/{org_id}/repositories/{repo_id}/index")
async def trigger_repository_index(
    org_id: uuid.UUID,
    repo_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    _require_csrf(request)
    await _install_manage_ctx(request, session, user, org_id)
    await enforce_rate_limit(request, policy="installation_manage", user_id=str(user.id))
    if not request.app.state.settings.rag_enabled:
        raise HTTPException(status_code=503, detail="Repository indexing is not enabled on the server")
    row = await session.get(Repository, repo_id)
    if row is None or row.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Repository not found")
    try:
        index_row = await index_queue.enqueue_repository_index(
            session, organization_id=org_id, repository_id=repo_id
        )
        await session.commit()
    except index_queue.IndexQueueError as exc:
        await session.rollback()
        detail = (
            "Repository not found in this organization"
            if exc.reason == "repository_not_found"
            else "Repository is inactive"
        )
        raise HTTPException(status_code=404, detail=detail) from None
    return _index_shape(index_row, repo_id)


# -- GitHub installation management (owner/admin, CSRF-protected) ---------


class AssociateInstallationRequest(BaseModel):
    github_installation_id: int = Field(gt=0)


def _require_csrf(request: Request) -> None:
    if not csrf_matches(request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")


async def _install_manage_ctx(request: Request, session: AsyncSession, user: User, org_id: uuid.UUID):
    try:
        ctx = await resolve_tenant_context(session, user_id=user.id, organization_id=org_id)
    except AuthenticationRequiredError:
        raise HTTPException(status_code=401, detail="Not authenticated") from None
    except (MembershipNotFoundError, InactiveAccountError):
        raise HTTPException(status_code=403, detail="No access to this organization") from None
    try:
        require_permission(ctx, Permission.INSTALL_MANAGE)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Only organization owners and admins can manage installations") from None
    return ctx


def _github_services(request: Request) -> tuple[GitHubInstallationService, RepositorySyncService]:
    install_service = getattr(request.app.state, "github_installation_service", None)
    sync_service = getattr(request.app.state, "github_repository_sync_service", None)
    if install_service is not None and sync_service is not None:
        return install_service, sync_service
    settings = request.app.state.settings
    if not settings.github_app_id or not settings.github_app_private_key:
        raise HTTPException(status_code=503, detail="GitHub App is not configured on the server")
    from codescope.integrations.github_app.cache import get_installation_token_cache
    from codescope.integrations.github_app.service import GitHubAppTokenService

    token_service = GitHubAppTokenService.from_settings(settings, get_installation_token_cache())
    install_service = GitHubInstallationService(token_service)
    return install_service, RepositorySyncService(token_service, install_service)


def _map_github_error(exc: Exception) -> HTTPException:
    if isinstance(exc, InstallationAlreadyClaimedError):
        return HTTPException(status_code=409, detail="This GitHub installation is already connected to another organization")
    if isinstance(exc, RepositoryOwnershipConflictError):
        return HTTPException(status_code=409, detail="A repository from this installation belongs to another organization")
    if isinstance(exc, InstallationNotFoundForLifecycleError):
        return HTTPException(status_code=404, detail="Installation not found in this organization")
    if isinstance(exc, InstallationNotActiveError):
        return HTTPException(status_code=409, detail="GitHub installation is not active")
    if isinstance(exc, InstallationIdentityMismatchError):
        return HTTPException(status_code=422, detail="GitHub installation identity does not match")
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail="Permission denied for this organization")
    if isinstance(exc, GitHubAppConfigError):
        return HTTPException(status_code=503, detail="GitHub App is not configured on the server")
    if isinstance(exc, GitHubInstallationNotFoundError):
        return HTTPException(status_code=404, detail="GitHub installation not found")
    if isinstance(exc, GitHubRateLimitError):
        return HTTPException(status_code=503, detail="GitHub API rate limit exceeded; try again later")
    if isinstance(exc, GitHubAuthError):
        return HTTPException(status_code=502, detail="GitHub rejected the server credentials; check the GitHub App configuration")
    if isinstance(exc, GitHubAppError):
        return HTTPException(status_code=502, detail="GitHub request failed; try again")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail="Invalid installation request")
    raise exc


def _installation_shape(row: GitHubInstallation) -> dict:
    return {
        "id": str(row.id),
        "github_installation_id": row.github_installation_id,
        "account_login": row.account_login,
        "account_type": row.account_type,
        "status": row.installation_status,
    }


async def _update_index_for_installation(
    request: Request,
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    installation_row_id: uuid.UUID,
    deactivated_ids: list[uuid.UUID] | None = None,
) -> None:
    """Enqueue active repositories and purge removed indexes after GitHub sync."""
    if not request.app.state.settings.rag_enabled:
        return
    active_ids = list(
        (
            await session.execute(
                select(Repository.id).where(
                    Repository.organization_id == org_id,
                    Repository.github_installation_id == installation_row_id,
                    Repository.repository_status == "active",
                )
            )
        ).scalars().all()
    )
    for repo_id in active_ids:
        await index_queue.enqueue_repository_index(
            session, organization_id=org_id, repository_id=repo_id
        )
    await index_queue.purge_repository_indexes(
        session, organization_id=org_id, repository_ids=deactivated_ids or []
    )


@router.post("/{org_id}/installations")
async def associate_installation(
    org_id: uuid.UUID,
    body: AssociateInstallationRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    _require_csrf(request)
    ctx = await _install_manage_ctx(request, session, user, org_id)
    await enforce_rate_limit(request, policy="installation_manage", user_id=str(user.id))
    install_service, _ = _github_services(request)
    try:
        row = await install_service.associate_installation(
            session, ctx=ctx, github_installation_id=body.github_installation_id
        )
        await _update_index_for_installation(
            request, session, org_id=org_id, installation_row_id=row.id
        )
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise _map_github_error(exc) from None
    return _installation_shape(row)


@router.post("/{org_id}/installations/{installation_row_id}/sync")
async def sync_installation(
    org_id: uuid.UUID,
    installation_row_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    _require_csrf(request)
    await _install_manage_ctx(request, session, user, org_id)
    await enforce_rate_limit(request, policy="installation_manage", user_id=str(user.id))
    row = await session.get(GitHubInstallation, installation_row_id)
    if row is None or row.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Installation not found in this organization")
    _, sync_service = _github_services(request)
    try:
        report = await sync_service.sync_installation_repositories(
            session, organization_id=org_id, installation_row_id=row.id
        )
        await _update_index_for_installation(
            request,
            session,
            org_id=org_id,
            installation_row_id=row.id,
            deactivated_ids=report.deactivated_ids,
        )
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise _map_github_error(exc) from None
    return {
        "created": report.created,
        "updated": report.updated,
        "unchanged": report.unchanged,
        "deactivated": report.deactivated,
        "reactivated": report.reactivated,
        "github_ids": report.github_ids,
    }


__all__ = ["router"]
