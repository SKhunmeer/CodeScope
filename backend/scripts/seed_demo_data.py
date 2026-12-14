"""Local demo seed for the Task 7 frontend preview.

DEMO FIXTURE DATA ONLY. These rows are fabricated test data for the
local preview. They are NOT real GitHub data and must never be seeded
into a production database. The frontend shows a visible "Demo data"
banner while this seed is in use.

Re-running the script replaces the previous demo rows (org slug
``acme-demo`` and the demo user). Password comes from
``DEMO_USER_PASSWORD`` (local demo default only).

Usage (from backend/):
    DATABASE_URL=... REDIS_URL=... .venv/bin/python scripts/seed_demo_data.py
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import asyncio
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    OrganizationMembership,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestReviewPublication,
    Repository,
    ReviewFinding,
    User,
)
from codescope.services.dashboard_auth import hash_password

DEMO_EMAIL = "demo@codescope.local"
DEMO_ORG_SLUG = "acme-demo"
HEAD_SHA_1 = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
HEAD_SHA_2 = "f0e1d2c3b4a5968778695a4b3c2d1e0f9a8b7c6d"


async def seed(session: AsyncSession) -> dict[str, str]:
    now = datetime.now(UTC)
    password = os.environ.get("DEMO_USER_PASSWORD", "demo-password-change-me")

    existing_org = (
        await session.execute(select(Organization).where(Organization.slug == DEMO_ORG_SLUG))
    ).scalar_one_or_none()
    if existing_org is not None:
        await session.delete(existing_org)
        await session.flush()
    existing_user = (
        await session.execute(select(User).where(User.email == DEMO_EMAIL))
    ).scalar_one_or_none()
    if existing_user is not None:
        await session.delete(existing_user)
        await session.flush()

    org = Organization(name="Acme (Demo)", slug=DEMO_ORG_SLUG, status="active")
    user = User(
        email=DEMO_EMAIL,
        display_name="Demo Developer",
        password_hash=hash_password(password),
        account_status="active",
    )
    session.add_all([org, user])
    await session.flush()
    membership = OrganizationMembership(
        organization_id=org.id, user_id=user.id, role="admin", status="active"
    )
    session.add(membership)
    await session.flush()

    installation = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=987654321,
        account_login="acme-demo-org",
        account_type="Organization",
        installation_status="active",
    )
    session.add(installation)
    await session.flush()

    widgets = Repository(
        organization_id=org.id,
        github_installation_id=installation.id,
        github_repository_id=111111111,
        name="widgets",
        full_name="acme-demo-org/widgets",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    api_server = Repository(
        organization_id=org.id,
        github_installation_id=installation.id,
        github_repository_id=222222222,
        name="api-server",
        full_name="acme-demo-org/api-server",
        default_branch="main",
        is_private=True,
        repository_status="active",
    )
    session.add_all([widgets, api_server])
    await session.flush()

    pr1 = PullRequest(
        organization_id=org.id,
        repository_id=widgets.id,
        github_pr_id="PR_kwDOdemo1",
        github_pr_number=42,
        title="Add user search endpoint with filtering",
        body="Adds GET /users with query filtering. Demo fixture PR.",
        state="open",
        merged=False,
        draft=False,
        head_branch="feat/user-search",
        base_branch="main",
        head_sha=HEAD_SHA_1,
        base_sha="b" * 40,
        author_login="octocat-demo",
        html_url="https://github.com/acme-demo-org/widgets/pull/42",
        files_sync_state="complete",
        files_expected_total=3,
        files_stored_count=3,
        github_created_at=now - timedelta(days=2),
        github_updated_at=now - timedelta(hours=3),
    )
    pr2 = PullRequest(
        organization_id=org.id,
        repository_id=api_server.id,
        github_pr_id="PR_kwDOdemo2",
        github_pr_number=7,
        title="Refactor auth middleware token parsing",
        body="Demo fixture PR.",
        state="open",
        merged=False,
        draft=True,
        head_branch="refactor/token-parsing",
        base_branch="main",
        head_sha=HEAD_SHA_2,
        base_sha="c" * 40,
        author_login="hubot-demo",
        html_url="https://github.com/acme-demo-org/api-server/pull/7",
        files_sync_state="complete",
        files_expected_total=2,
        files_stored_count=2,
        github_created_at=now - timedelta(days=1),
        github_updated_at=now - timedelta(hours=1),
    )
    pr3 = PullRequest(
        organization_id=org.id,
        repository_id=widgets.id,
        github_pr_id="PR_kwDOdemo3",
        github_pr_number=41,
        title="Bump dependencies (merged, no review yet)",
        body="Demo fixture PR.",
        state="closed",
        merged=True,
        draft=False,
        head_branch="chore/deps",
        base_branch="main",
        head_sha="d" * 40,
        base_sha="e" * 40,
        author_login="octocat-demo",
        html_url="https://github.com/acme-demo-org/widgets/pull/41",
        files_sync_state="pending",
        github_created_at=now - timedelta(days=6),
        github_updated_at=now - timedelta(days=5),
        github_closed_at=now - timedelta(days=5),
        github_merged_at=now - timedelta(days=5),
    )
    session.add_all([pr1, pr2, pr3])
    await session.flush()

    files = [
        PullRequestFile(
            pull_request_id=pr1.id, organization_id=org.id,
            filename="src/users/search.py", status="added",
            additions=84, deletions=0, changes=84,
            patch="@@ -0,0 +1,84 @@\n+def search_users(q):\n+    cursor.execute(f\"SELECT * FROM users WHERE name LIKE '%{q}%'\")",
            patch_missing=False, commit_sha=HEAD_SHA_1, synced_at=now,
        ),
        PullRequestFile(
            pull_request_id=pr1.id, organization_id=org.id,
            filename="src/users/routes.py", status="modified",
            additions=31, deletions=12, changes=43,
            patch="@@ -10,6 +10,9 @@\n+    results = search_users(request.args.get('q', ''))",
            patch_missing=False, commit_sha=HEAD_SHA_1, synced_at=now,
        ),
        PullRequestFile(
            pull_request_id=pr1.id, organization_id=org.id,
            filename="tests/test_search.py", status="added",
            additions=46, deletions=0, changes=46,
            patch=None, patch_missing=True, commit_sha=HEAD_SHA_1, synced_at=now,
        ),
    ]
    session.add_all(files)
    await session.flush()

    review1 = PullRequestReview(
        organization_id=org.id,
        pull_request_id=pr1.id,
        reviewed_commit_sha=HEAD_SHA_1,
        provider_name="demo-provider",
        model_name="demo-model-1",
        prompt_version="v1",
        review_status="completed",
        summary=(
            "Demo review: the search endpoint works, but the SQL query "
            "builds user input into the statement. Fix the injection risk "
            "before merging. One finding could not be posted inline and "
            "falls back to this summary."
        ),
        finding_count=4,
        files_reviewed=2,
        files_skipped=1,
        attempt_count=1,
        reviewed_at=now - timedelta(hours=2),
    )
    session.add(review1)
    await session.flush()

    findings = [
        ReviewFinding(
            review_id=review1.id, pull_request_id=pr1.id, organization_id=org.id,
            repository_id=widgets.id, reviewed_commit_sha=HEAD_SHA_1,
            filename="src/users/search.py", line_start=12, line_end=14,
            severity="critical", category="security",
            title="SQL injection via f-string query",
            explanation="User input q is interpolated directly into the SQL string. An attacker can break out of the LIKE pattern and alter the query.",
            evidence="cursor.execute(f\"SELECT * FROM users WHERE name LIKE '%{q}%'\")",
            suggested_fix="Use a parameterized query: cursor.execute(\"SELECT * FROM users WHERE name LIKE %s\", (pattern,)).",
            confidence=96, finding_status="open",
            inline_status="published_inline", inline_reason=None,
        ),
        ReviewFinding(
            review_id=review1.id, pull_request_id=pr1.id, organization_id=org.id,
            repository_id=widgets.id, reviewed_commit_sha=HEAD_SHA_1,
            filename="src/users/routes.py", line_start=18, line_end=18,
            severity="high", category="null_handling",
            title="Missing q parameter is not handled explicitly",
            explanation="request.args.get('q', '') returns an empty string when q is absent, which silently returns all users instead of a validation error.",
            evidence="results = search_users(request.args.get('q', ''))",
            suggested_fix="Validate that q is present and non-empty, and return 400 otherwise.",
            confidence=88, finding_status="open",
            inline_status="published_inline", inline_reason=None,
        ),
        ReviewFinding(
            review_id=review1.id, pull_request_id=pr1.id, organization_id=org.id,
            repository_id=widgets.id, reviewed_commit_sha=HEAD_SHA_1,
            filename="src/users/search.py", line_start=20, line_end=24,
            severity="medium", category="performance",
            title="Leading wildcard LIKE prevents index use",
            explanation="A pattern starting with % cannot use a normal B-tree index, so this scans the whole users table on every request.",
            evidence="WHERE name LIKE '%{q}%'",
            suggested_fix="Consider a trigram index or a dedicated search service if the table grows.",
            confidence=74, finding_status="open",
            inline_status="summary_only", inline_reason="line_out_of_diff",
        ),
        ReviewFinding(
            review_id=review1.id, pull_request_id=pr1.id, organization_id=org.id,
            repository_id=widgets.id, reviewed_commit_sha=HEAD_SHA_1,
            filename="tests/test_search.py", line_start=None, line_end=None,
            severity="low", category="maintainability",
            title="No test for empty query behavior",
            explanation="The added tests cover matching users but not the empty-q path, which currently returns every user.",
            evidence=None,
            suggested_fix="Add a test asserting the response when q is empty or missing.",
            confidence=65, finding_status="open",
            inline_status="summary_only", inline_reason="file_level_finding",
        ),
    ]
    session.add_all(findings)
    await session.flush()

    publication1 = PullRequestReviewPublication(
        organization_id=org.id,
        repository_id=widgets.id,
        pull_request_id=pr1.id,
        review_id=review1.id,
        reviewed_commit_sha=HEAD_SHA_1,
        publication_status="partially_published",
        github_review_id=555000111,
        github_review_url="https://github.com/acme-demo-org/widgets/pull/42#pullrequestreview-555000111",
        attempt_count=1,
        max_attempts=5,
        last_attempt_at=now - timedelta(hours=2),
        published_at=now - timedelta(hours=2),
        failure_reason=None,
        summary_only=False,
    )
    session.add(publication1)
    await session.flush()

    review2 = PullRequestReview(
        organization_id=org.id,
        pull_request_id=pr2.id,
        reviewed_commit_sha=HEAD_SHA_2,
        provider_name="demo-provider",
        model_name="demo-model-1",
        prompt_version="v1",
        review_status="completed",
        summary="Demo review: token parsing refactor looks clean. Publication is still pending in this fixture.",
        finding_count=1,
        files_reviewed=2,
        files_skipped=0,
        attempt_count=1,
        reviewed_at=now - timedelta(minutes=40),
    )
    session.add(review2)
    await session.flush()
    session.add(
        ReviewFinding(
            review_id=review2.id, pull_request_id=pr2.id, organization_id=org.id,
            repository_id=api_server.id, reviewed_commit_sha=HEAD_SHA_2,
            filename="src/auth/middleware.py", line_start=44, line_end=46,
            severity="medium", category="error_handling",
            title="Expired token raises generic 500",
            explanation="An expired token falls into the generic exception handler and returns 500 instead of 401.",
            evidence="except Exception: return Response(status_code=500)",
            suggested_fix="Catch the token-expired case separately and return 401.",
            confidence=81, finding_status="open",
            inline_status="pending", inline_reason=None,
        )
    )
    await session.flush()
    publication2 = PullRequestReviewPublication(
        organization_id=org.id,
        repository_id=api_server.id,
        pull_request_id=pr2.id,
        review_id=review2.id,
        reviewed_commit_sha=HEAD_SHA_2,
        publication_status="pending",
        attempt_count=0,
        max_attempts=5,
    )
    session.add(publication2)
    await session.flush()

    return {
        "org_id": str(org.id),
        "user_id": str(user.id),
        "pr1_review_id": str(review1.id),
        "pr2_review_id": str(review2.id),
    }


async def main() -> None:
    database_url = os.environ["DATABASE_URL"]
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        ids = await seed(session)
        await session.commit()
    await engine.dispose()
    print({k: v for k, v in ids.items()})


if __name__ == "__main__":
    asyncio.run(main())
