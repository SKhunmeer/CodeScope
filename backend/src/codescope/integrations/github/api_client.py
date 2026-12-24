"""Async GitHub REST API client for installation-scoped calls.

Uses installation access tokens from the Task 3.1 token service. The token
value is held only for the life of one client instance and is never logged.
Transient failures (timeouts, network errors, 5xx) are retried a bounded
number of times with backoff and jitter. Rate-limit responses carry the
`Retry-After` value when GitHub sends one and are not retried here, so the
caller decides how long to wait. Permanent failures (401/403, 404) raise
immediately.

Pull request data (Task 3) uses:
- `GET /repos/{owner}/{repo}/pulls/{number}` for PR details.
- `GET /repos/{owner}/{repo}/pulls/{number}/files` for changed files,
  paginated with `per_page=100`. GitHub caps this endpoint at 3000
  files; the client stops at that cap and reports `truncated=True`
  instead of silently dropping data.

HTTP status mapping (shared with the token exchanger's rules):
- 401/403 -> GitHubAuthError (403 with x-ratelimit-remaining: 0 -> rate limit)
- 404    -> GitHubInstallationNotFoundError
- 429    -> GitHubRateLimitError (with retry_after_seconds when present)
- 5xx    -> GitHubTransientError (retryable by the bounded retry loop)
- other non-2xx -> GitHubTransientError without retry semantics handled here
"""

from __future__ import annotations

import asyncio
import base64
import random
from urllib.parse import quote
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
    GitHubValidationError,
)
from codescope.observability.logging import get_logger

logger = get_logger(__name__)

@dataclass(frozen=True, slots=True)
class GitHubInstallationDetails:
    """Installation identity as reported by GitHub (never secrets)."""

    github_installation_id: int
    account_login: str
    account_type: str
    suspended: bool = False


@dataclass(frozen=True, slots=True)
class GitHubRepositoryData:
    """One repository accessible to an installation (never secrets)."""

    github_repository_id: int
    name: str
    full_name: str
    default_branch: str
    is_private: bool


@dataclass(frozen=True, slots=True)
class GitHubPullRequestData:
    """Pull request details as reported by GitHub (never secrets)."""

    github_pr_id: str
    github_pr_number: int
    title: str
    state: str  # "open" or "closed" as reported by the API
    merged: bool
    draft: bool
    head_ref: str
    head_sha: str
    base_ref: str
    base_sha: str | None = None
    changed_files: int | None = None


@dataclass(frozen=True, slots=True)
class GitHubPullRequestFileData:
    """One changed file in a pull request (never secrets)."""

    filename: str
    status: str  # added | modified | removed | renamed (GitHub may add more)
    additions: int
    deletions: int
    changes: int
    patch: str | None = None
    previous_filename: str | None = None


@dataclass(frozen=True, slots=True)
class GitHubPullRequestFilesResult:
    """All changed files for one PR, plus whether GitHub was truncated.

    `truncated` is True when the listing hit GitHub's 3000-file cap for
    the files endpoint (or page budget) before the last page, so the
    caller can record partial ingestion instead of pretending to be
    complete. `expected_total` is the `changed_files` count from the PR
    details when known, for the same reason.
    """

    files: list[GitHubPullRequestFileData]
    truncated: bool = False
    expected_total: int | None = None


@dataclass(frozen=True, slots=True)
class GitHubBranchHead:
    """Head commit and tree SHA for a repository branch."""

    commit_sha: str
    tree_sha: str


@dataclass(frozen=True, slots=True)
class GitHubTreeEntry:
    """One entry of a recursive Git tree."""

    path: str
    entry_type: str  # blob | tree | commit
    sha: str
    size: int | None = None


@dataclass(frozen=True, slots=True)
class GitHubTreeResult:
    """A recursive Git tree listing, with the truncation flag GitHub sends."""

    tree_sha: str
    entries: list[GitHubTreeEntry]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class GitHubReviewCommentData:
    path: str = ""
    line: int | None = None
    side: str = ""
    body: str = ""


@dataclass(frozen=True, slots=True)
class GitHubReviewData:
    github_review_id: int
    html_url: str | None = None
    body: str = ""
    commit_id: str | None = None
    state: str = ""


@dataclass(frozen=True, slots=True)
class GitHubReviewCommentItem:
    github_comment_id: int
    path: str = ""
    body: str = ""
    pull_request_review_id: int | None = None

# GitHub caps the PR files endpoint at 3000 files total.
MAX_PR_FILES = 3000
# Bounded page budget; at 100 per page this allows 300k files of paging
# attempts, but MAX_PR_FILES stops collection far earlier on real data.
MAX_PR_FILE_PAGES = 30


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None  # HTTP-date form unsupported; caller applies default backoff


def _raise_for_status(resp: httpx.Response, *, not_found_message: str) -> None:
    status = resp.status_code
    if 200 <= status < 300:
        return
    if status in (401, 403):
        if status == 403 and resp.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubRateLimitError(retry_after_seconds=_parse_retry_after(resp.headers))
        logger.warning("github.api_auth_failed", status_code=status)
        raise GitHubAuthError("GitHub API authentication/authorization failed")
    if status == 404:
        raise GitHubInstallationNotFoundError(not_found_message)
    if status == 429:
        raise GitHubRateLimitError(retry_after_seconds=_parse_retry_after(resp.headers))
    if status == 422:
        raise GitHubValidationError("GitHub API validation failed (422)")
    # 5xx and any other unexpected status: treat as transient. The retry
    # loop in _get_json decides whether to retry based on the exception type.
    raise GitHubTransientError(f"GitHub API error ({status})")


class GitHubInstallationClient:
    """Calls GitHub endpoints with one installation's access token."""

    def __init__(
        self,
        *,
        installation_token: str,
        api_base_url: str,
        api_version: str,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        max_transient_retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if not installation_token:
            raise GitHubAppConfigError("installation token is required")
        self._token = installation_token
        self._base = api_base_url.rstrip("/")
        self._api_version = api_version
        self._timeout = timeout_seconds
        self._transport = transport
        self._max_transient_retries = max_transient_retries
        self._sleep: Callable[[float], Awaitable[None]] = sleep or asyncio.sleep
        self._client: httpx.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": self._api_version,
        }

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base,
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
                headers=self._headers(),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> GitHubInstallationClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def _get_json_once(self, path: str, params: dict[str, Any] | None) -> tuple[Any, httpx.Headers]:
        client = self._http_client()
        try:
            resp = await client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise GitHubTransientError("GitHub API request timed out") from exc
        except httpx.RequestError as exc:
            raise GitHubTransientError("GitHub API network/request error") from exc
        _raise_for_status(resp, not_found_message="GitHub resource not found")
        try:
            return resp.json(), resp.headers
        except Exception as exc:  # noqa: BLE001
            raise GitHubTransientError("Invalid JSON response from GitHub API") from exc

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> tuple[Any, httpx.Headers]:
        last_exc: GitHubTransientError | None = None
        for attempt in range(self._max_transient_retries + 1):
            try:
                return await self._get_json_once(path, params)
            except GitHubTransientError as exc:
                last_exc = exc
                if attempt < self._max_transient_retries:
                    delay = min(2.0**attempt, 4.0) + random.uniform(0, 0.25)  # noqa: S311 - jitter only
                    logger.warning(
                        "github.api_transient_retry",
                        attempt=attempt + 1,
                        delay_seconds=round(delay, 3),
                    )
                    await self._sleep(delay)
                    continue
                raise
        assert last_exc is not None  # unreachable; keeps type checkers happy
        raise last_exc

    async def get_installation(self, github_installation_id: int) -> GitHubInstallationDetails:
        """Fetch installation identity. Uses the caller token's own installation.

        GitHub resolves `GET /installation` against the installation token,
        so the returned id must match the token's installation. Callers must
        verify that match before persisting anything.
        """
        if github_installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")
        data, _ = await self._get_json("/installation")
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub installation response malformed")
        inst_id = data.get("id")
        account = data.get("account") or {}
        login = account.get("login") if isinstance(account, dict) else None
        acct_type = account.get("type") if isinstance(account, dict) else None
        if not isinstance(inst_id, int) or not isinstance(login, str) or not login or not isinstance(acct_type, str) or not acct_type:
            raise GitHubTransientError("GitHub installation response missing identity fields")
        return GitHubInstallationDetails(
            github_installation_id=inst_id,
            account_login=login,
            account_type=acct_type,
            suspended=bool(data.get("suspended_by")),
        )

    async def list_repositories(self, github_installation_id: int) -> list[GitHubRepositoryData]:
        """Fetch every repository accessible to the installation (all pages).

        Raises on any page failure. Partial results are never returned, so
        callers cannot reconcile (deactivate) from an incomplete listing.
        """
        if github_installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")
        collected: list[GitHubRepositoryData] = []
        page = 1
        per_page = 100
        while True:
            data, headers = await self._get_json(
                "/installation/repositories",
                params={"per_page": per_page, "page": page},
            )
            if not isinstance(data, dict):
                raise GitHubTransientError("GitHub repositories response malformed")
            total = data.get("total_count")
            if not isinstance(total, int) or total < 0:
                raise GitHubTransientError("GitHub repositories response missing total_count")
            repos = data.get("repositories")
            if not isinstance(repos, list):
                raise GitHubTransientError("GitHub repositories response missing list")
            for item in repos:
                collected.append(self._parse_repository(item))
            if len(collected) >= total:
                break
            if len(repos) < per_page:
                break
            link = headers.get("link", "")
            if link and 'rel="next"' not in link:
                break
            page += 1
        return collected

    async def get_branch_head(self, full_name: str, branch: str) -> GitHubBranchHead:
        """Resolve a branch name to its head commit SHA and root tree SHA."""
        owner_repo = self._validate_full_name(full_name)
        branch_name = (branch or "").strip()
        if not branch_name:
            raise GitHubAppConfigError("branch name is required")
        data, _ = await self._get_json(
            f"/repos/{owner_repo}/branches/{quote(branch_name, safe='')}"
        )
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub branch response malformed")
        commit = data.get("commit")
        if not isinstance(commit, dict):
            raise GitHubTransientError("GitHub branch response missing commit")
        commit_sha = commit.get("sha")
        inner = commit.get("commit")
        tree = inner.get("tree") if isinstance(inner, dict) else None
        tree_sha = tree.get("sha") if isinstance(tree, dict) else None
        if not isinstance(commit_sha, str) or not commit_sha or not isinstance(tree_sha, str) or not tree_sha:
            raise GitHubTransientError("GitHub branch response missing SHAs")
        return GitHubBranchHead(commit_sha=commit_sha, tree_sha=tree_sha)

    async def get_repository_tree(self, full_name: str, tree_sha: str) -> GitHubTreeResult:
        """Fetch the full recursive Git tree for one tree SHA.

        Raises when GitHub reports truncation instead of returning a partial
        listing; callers must not treat a truncated tree as complete.
        """
        owner_repo = self._validate_full_name(full_name)
        ref = (tree_sha or "").strip()
        if not ref:
            raise GitHubAppConfigError("tree SHA is required")
        data, _ = await self._get_json(
            f"/repos/{owner_repo}/git/trees/{ref}",
            params={"recursive": "1"},
        )
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub tree response malformed")
        tree = data.get("tree")
        sha = data.get("sha")
        if not isinstance(tree, list) or not isinstance(sha, str) or not sha:
            raise GitHubTransientError("GitHub tree response missing entries")
        entries: list[GitHubTreeEntry] = []
        for item in tree:
            if not isinstance(item, dict):
                raise GitHubTransientError("GitHub tree entry malformed")
            path = item.get("path")
            entry_type = item.get("type")
            entry_sha = item.get("sha")
            if (
                not isinstance(path, str) or not path
                or not isinstance(entry_type, str) or not entry_type
                or not isinstance(entry_sha, str) or not entry_sha
            ):
                raise GitHubTransientError("GitHub tree entry missing fields")
            size = item.get("size")
            entries.append(
                GitHubTreeEntry(
                    path=path,
                    entry_type=entry_type,
                    sha=entry_sha,
                    size=size if isinstance(size, int) and size >= 0 else None,
                )
            )
        return GitHubTreeResult(
            tree_sha=sha,
            entries=entries,
            truncated=bool(data.get("truncated") is True),
        )

    async def get_blob_text(self, full_name: str, blob_sha: str) -> str | None:
        """Fetch one Git blob and decode it as UTF-8 text.

        Returns None for content that is not valid UTF-8 (binary). API
        failures still raise so callers can distinguish binary skips from
        fetch failures.
        """
        owner_repo = self._validate_full_name(full_name)
        sha = (blob_sha or "").strip()
        if not sha:
            raise GitHubAppConfigError("blob SHA is required")
        data, _ = await self._get_json(f"/repos/{owner_repo}/git/blobs/{sha}")
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub blob response malformed")
        encoding = data.get("encoding")
        content = data.get("content")
        if encoding != "base64" or not isinstance(content, str):
            raise GitHubTransientError("GitHub blob response missing base64 content")
        try:
            raw = base64.b64decode(content)
        except Exception as exc:  # noqa: BLE001
            raise GitHubTransientError("GitHub blob content is not valid base64") from exc
        if b"\x00" in raw:
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None

    async def get_pull_request(self, full_name: str, number: int) -> GitHubPullRequestData:
        """Fetch one pull request by number. Raises on any failure."""
        if number <= 0:
            raise GitHubAppConfigError("pull request number must be positive")
        owner_repo = self._validate_full_name(full_name)
        data, _ = await self._get_json(f"/repos/{owner_repo}/pulls/{number}")
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub pull request response malformed")
        return self._parse_pull_request(data)

    async def list_pull_request_files(
        self,
        full_name: str,
        number: int,
        *,
        expected_total: int | None = None,
    ) -> GitHubPullRequestFilesResult:
        """Fetch every changed file for one PR (all pages, capped).

        Paginates with `per_page=100` until GitHub returns a short page
        or the 3000-file GitHub cap / page budget is reached. Raises on
        any page failure: partial results are never returned as if
        complete. `truncated` records the capped case explicitly.
        """
        if number <= 0:
            raise GitHubAppConfigError("pull request number must be positive")
        owner_repo = self._validate_full_name(full_name)
        collected: list[GitHubPullRequestFileData] = []
        truncated = False
        page = 1
        per_page = 100
        while True:
            data, headers = await self._get_json(
                f"/repos/{owner_repo}/pulls/{number}/files",
                params={"per_page": per_page, "page": page},
            )
            if not isinstance(data, list):
                raise GitHubTransientError("GitHub pull request files response malformed")
            for item in data:
                collected.append(self._parse_pull_request_file(item))
            if len(data) < per_page:
                break
            if len(collected) >= MAX_PR_FILES:
                truncated = True
                break
            if page >= MAX_PR_FILE_PAGES:
                truncated = True
                break
            link = headers.get("link", "")
            if link and 'rel="next"' not in link:
                break
            page += 1
        if expected_total is not None and len(collected) < expected_total and not truncated:
            # GitHub reported more changed files than it returned (for
            # example past the endpoint cap). Record, do not hide.
            truncated = True
        if len(collected) > MAX_PR_FILES:
            collected = collected[:MAX_PR_FILES]
            truncated = True
        return GitHubPullRequestFilesResult(files=collected, truncated=truncated, expected_total=expected_total)

    async def _post_json_once(self, path: str, payload: dict[str, Any]) -> tuple[Any, httpx.Headers]:
        client = self._http_client()
        try:
            resp = await client.post(path, json=payload)
        except httpx.TimeoutException as exc:
            raise GitHubTransientError("GitHub API request timed out") from exc
        except httpx.RequestError as exc:
            raise GitHubTransientError("GitHub API network/request error") from exc
        _raise_for_status(resp, not_found_message="GitHub resource not found")
        try:
            return resp.json(), resp.headers
        except Exception as exc:  # noqa: BLE001
            raise GitHubTransientError("Invalid JSON response from GitHub API") from exc

    async def _list_paginated(self, path: str, *, per_page: int = 100, max_pages: int = 30) -> list[Any]:
        collected: list[Any] = []
        page = 1
        while page <= max_pages:
            data, headers = await self._get_json(path, params={"per_page": per_page, "page": page})
            if not isinstance(data, list):
                raise GitHubTransientError("GitHub list response malformed")
            collected.extend(data)
            if len(data) < per_page:
                break
            link = headers.get("link", "")
            if link and 'rel="next"' not in link:
                break
            page += 1
        return collected

    async def create_pull_request_review(
        self,
        full_name: str,
        number: int,
        *,
        commit_id: str,
        body: str,
        event: str = "COMMENT",
        comments: list[GitHubReviewCommentData] | None = None,
    ) -> GitHubReviewData:
        """Create one PR review. No blind retry: the caller reconciles
        on transient/timeout because GitHub has no idempotency key."""
        if number <= 0:
            raise GitHubAppConfigError("pull request number must be positive")
        owner_repo = self._validate_full_name(full_name)
        payload: dict[str, Any] = {
            "commit_id": commit_id,
            "body": body,
            "event": event,
        }
        if comments:
            payload["comments"] = [
                {"path": c.path, "line": c.line, "side": c.side, "body": c.body}
                for c in comments
            ]
        data, _ = await self._post_json_once(
            f"/repos/{owner_repo}/pulls/{number}/reviews", payload
        )
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub review response malformed")
        return self._parse_review(data)

    async def list_pull_request_reviews(self, full_name: str, number: int) -> list[GitHubReviewData]:
        if number <= 0:
            raise GitHubAppConfigError("pull request number must be positive")
        owner_repo = self._validate_full_name(full_name)
        items = await self._list_paginated(f"/repos/{owner_repo}/pulls/{number}/reviews")
        return [self._parse_review(i) for i in items]

    async def list_pull_request_comments(self, full_name: str, number: int) -> list[GitHubReviewCommentItem]:
        if number <= 0:
            raise GitHubAppConfigError("pull request number must be positive")
        owner_repo = self._validate_full_name(full_name)
        items = await self._list_paginated(f"/repos/{owner_repo}/pulls/{number}/comments")
        out: list[GitHubReviewCommentItem] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            cid = item.get("id")
            if not isinstance(cid, int):
                continue
            out.append(
                GitHubReviewCommentItem(
                    github_comment_id=cid,
                    path=item.get("path") if isinstance(item.get("path"), str) else "",
                    body=item.get("body") if isinstance(item.get("body"), str) else "",
                    pull_request_review_id=item.get("pull_request_review_id") if isinstance(item.get("pull_request_review_id"), int) else None,
                )
            )
        return out

    @staticmethod
    def _parse_review(data: Any) -> GitHubReviewData:
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub review response malformed")
        rid = data.get("id")
        if not isinstance(rid, int) or rid <= 0:
            raise GitHubTransientError("GitHub review response missing id")
        return GitHubReviewData(
            github_review_id=rid,
            html_url=data.get("html_url") if isinstance(data.get("html_url"), str) else None,
            body=data.get("body") if isinstance(data.get("body"), str) else "",
            commit_id=data.get("commit_id") if isinstance(data.get("commit_id"), str) else None,
            state=data.get("state") if isinstance(data.get("state"), str) else "",
        )

    @staticmethod
    def _validate_full_name(full_name: str) -> str:
        value = (full_name or "").strip()
        parts = [p for p in value.split("/") if p]
        if len(parts) != 2:
            raise GitHubAppConfigError("repository full_name must be owner/repo")
        return f"{parts[0]}/{parts[1]}"

    @staticmethod
    def _parse_pull_request(data: dict[str, Any]) -> GitHubPullRequestData:
        node_id = data.get("node_id")
        number = data.get("number")
        title = data.get("title")
        state = data.get("state")
        head = data.get("head")
        base = data.get("base")
        if (
            not isinstance(node_id, str) or not node_id
            or not isinstance(number, int) or number <= 0
            or not isinstance(title, str) or not title
            or state not in ("open", "closed")
            or not isinstance(head, dict) or not isinstance(base, dict)
        ):
            raise GitHubTransientError("GitHub pull request response missing fields")
        head_ref = head.get("ref")
        head_sha = head.get("sha")
        base_ref = base.get("ref")
        if (
            not isinstance(head_ref, str) or not head_ref
            or not isinstance(head_sha, str) or not head_sha
            or not isinstance(base_ref, str) or not base_ref
        ):
            raise GitHubTransientError("GitHub pull request response missing branch fields")
        base_sha = base.get("sha")
        changed_files = data.get("changed_files")
        return GitHubPullRequestData(
            github_pr_id=node_id,
            github_pr_number=number,
            title=title,
            state=state,
            merged=data.get("merged") is True,
            draft=data.get("draft") is True,
            head_ref=head_ref,
            head_sha=head_sha,
            base_ref=base_ref,
            base_sha=base_sha if isinstance(base_sha, str) and base_sha else None,
            changed_files=changed_files if isinstance(changed_files, int) and changed_files >= 0 else None,
        )

    @staticmethod
    def _parse_pull_request_file(item: Any) -> GitHubPullRequestFileData:
        if not isinstance(item, dict):
            raise GitHubTransientError("GitHub pull request file entry malformed")
        filename = item.get("filename")
        status = item.get("status")
        additions = item.get("additions")
        deletions = item.get("deletions")
        changes = item.get("changes")
        if (
            not isinstance(filename, str) or not filename
            or not isinstance(status, str) or not status
            or not isinstance(additions, int) or additions < 0
            or not isinstance(deletions, int) or deletions < 0
            or not isinstance(changes, int) or changes < 0
        ):
            raise GitHubTransientError("GitHub pull request file entry missing fields")
        patch = item.get("patch")
        previous = item.get("previous_filename")
        return GitHubPullRequestFileData(
            filename=filename,
            status=status,
            additions=additions,
            deletions=deletions,
            changes=changes,
            patch=patch if isinstance(patch, str) and patch else None,
            previous_filename=previous if isinstance(previous, str) and previous else None,
        )

    @staticmethod
    def _parse_repository(item: Any) -> GitHubRepositoryData:
        if not isinstance(item, dict):
            raise GitHubTransientError("GitHub repository entry malformed")
        repo_id = item.get("id")
        name = item.get("name")
        full_name = item.get("full_name")
        default_branch = item.get("default_branch") or "main"
        private = item.get("private")
        if (
            not isinstance(repo_id, int)
            or not isinstance(name, str) or not name
            or not isinstance(full_name, str) or not full_name
            or not isinstance(default_branch, str) or not default_branch
            or not isinstance(private, bool)
        ):
            raise GitHubTransientError("GitHub repository entry missing fields")
        return GitHubRepositoryData(
            github_repository_id=repo_id,
            name=name,
            full_name=full_name,
            default_branch=default_branch,
            is_private=private,
        )
