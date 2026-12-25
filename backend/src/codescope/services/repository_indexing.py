"""Repository code indexing service (Task 11).

Fetches a repository's default-branch tree and file blobs from GitHub,
chunks source files, embeds changed chunks, and writes tenant-scoped
``code_chunks`` rows.

Incremental behavior:

- A file whose stored chunks all carry the same Git blob SHA as the tree
  entry is unchanged: no blob fetch, no embedding, no writes.
- Changed/new files replace all their chunks (delete + insert) inside the
  caller's transaction, so a failure rolls back to the previous index.
- Files removed from the tree (or skipped for size/binary) have stale
  chunks deleted.

Safety rules match the other GitHub services:

- Only trusted installation/repository rows drive the fetch; tenant
  ownership is checked before any write.
- The complete tree must not be truncated. A truncated tree fails with a
  permanent error instead of indexing a partial view as complete.
- The caller (index worker) owns the transaction; failures roll back.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.ai.embeddings import EmbeddingProvider
from codescope.ai.providers import (
    AIProviderConfigError,
    AIProviderError,
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
)
from codescope.infrastructure.database.models import (
    CodeChunk,
    GitHubInstallation,
    Repository,
    RepositoryIndex,
)
from codescope.infrastructure.database.models.repository_index import EMBEDDING_DIMENSIONS
from codescope.integrations.github.api_client import GitHubInstallationClient
from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAppError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
)
from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_rag_index_processed, record_rag_index_run
from codescope.rag.chunking import chunk_file, is_indexable_path
from codescope.services import tenant_repos

logger = get_logger(__name__)

_EMBED_BATCH_TEXTS = 128


class IndexingError(Exception):
    """Base indexing error with a fixed machine reason."""

    def __init__(self, reason: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds


class IndexPermanentError(IndexingError):
    """Indexing cannot succeed without a change (fail, do not retry)."""


class IndexTransientError(IndexingError):
    """Indexing failed transiently (retry later)."""


@dataclass(slots=True)
class IndexRunReport:
    files_seen: int = 0
    files_indexed: int = 0
    files_unchanged: int = 0
    files_skipped: int = 0
    files_removed: int = 0
    chunks_written: int = 0
    chunks_deleted: int = 0
    commit_sha: str = ""
    duration_seconds: float = 0.0


class RepositoryIndexService:
    """Index one repository's source code into embedded chunks."""

    def __init__(
        self,
        token_service: object,
        embedding_provider: EmbeddingProvider,
        *,
        client_factory: Callable[[str], GitHubInstallationClient] | None = None,
        max_file_bytes: int = 200_000,
        max_files: int = 2000,
        chunk_max_chars: int = 2400,
        chunk_overlap_chars: int = 200,
    ) -> None:
        self._token_service = token_service
        self._embeddings = embedding_provider
        self._client_factory = client_factory
        self._max_file_bytes = max_file_bytes
        self._max_files = max_files
        self._chunk_max_chars = chunk_max_chars
        self._chunk_overlap_chars = chunk_overlap_chars

    async def aclose(self) -> None:
        """Close the underlying embedding HTTP client during worker shutdown."""
        close = getattr(self._embeddings, "aclose", None)
        if close is not None:
            await close()

    async def _client_for(self, github_installation_id: int) -> GitHubInstallationClient:
        try:
            access = await self._token_service.get_installation_access_token(github_installation_id)  # type: ignore[attr-defined]
        except GitHubRateLimitError as exc:
            raise IndexTransientError("github_rate_limited", retry_after_seconds=exc.retry_after_seconds) from exc
        except GitHubTransientError as exc:
            raise IndexTransientError("github_transient_error") from exc
        except (GitHubAuthError, GitHubAppConfigError, GitHubInstallationNotFoundError) as exc:
            raise IndexPermanentError("github_permanent_error") from exc
        except GitHubAppError as exc:
            raise IndexTransientError("github_error") from exc
        if self._client_factory is not None:
            return self._client_factory(access.token)
        settings = self._token_service._settings  # type: ignore[attr-defined]  # noqa: SLF001
        return GitHubInstallationClient(
            installation_token=access.token,
            api_base_url=settings.github_api_base_url,
            api_version=settings.github_api_version,
        )

    @staticmethod
    def _map_github_error(exc: Exception) -> IndexingError:
        if isinstance(exc, GitHubRateLimitError):
            return IndexTransientError("github_rate_limited", retry_after_seconds=exc.retry_after_seconds)
        if isinstance(exc, GitHubTransientError):
            return IndexTransientError("github_transient_error")
        if isinstance(exc, (GitHubAuthError, GitHubAppConfigError, GitHubInstallationNotFoundError, GitHubAppError)):
            return IndexPermanentError("github_permanent_error")
        return IndexTransientError("github_error")

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _EMBED_BATCH_TEXTS):
            batch = texts[start : start + _EMBED_BATCH_TEXTS]
            try:
                batch_vectors = await self._embeddings.embed_texts(batch)
            except AIProviderRateLimitError as exc:
                raise IndexTransientError(
                    "embedding_rate_limited", retry_after_seconds=exc.retry_after_seconds
                ) from exc
            except AIProviderTransientError as exc:
                raise IndexTransientError("embedding_transient_error") from exc
            except AIProviderPermanentError as exc:
                raise IndexPermanentError("embedding_permanent_error") from exc
            except AIProviderConfigError as exc:
                raise IndexPermanentError("embedding_not_configured") from exc
            except AIProviderError as exc:
                raise IndexTransientError("embedding_error") from exc
            if len(batch_vectors) != len(batch):
                raise IndexTransientError("embedding_count_mismatch")
            for vector in batch_vectors:
                if len(vector) != self._embeddings.dimensions or len(vector) != EMBEDDING_DIMENSIONS:
                    raise IndexPermanentError("embedding_dimension_mismatch")
            vectors.extend(batch_vectors)
        return vectors

    async def index_repository(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        repository_id: uuid.UUID,
    ) -> IndexRunReport:
        """Index one repository's default branch. Caller commits."""
        started = time.monotonic()
        try:
            report = await self._run(
                session, organization_id=organization_id, repository_id=repository_id
            )
        except Exception:
            # Include unexpected failures so no index run goes uncounted.
            record_rag_index_run("error", time.monotonic() - started)
            raise
        report.duration_seconds = time.monotonic() - started
        record_rag_index_run("ok", report.duration_seconds)
        record_rag_index_processed(files=report.files_indexed, chunks=report.chunks_written)
        return report

    async def _run(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        repository_id: uuid.UUID,
    ) -> IndexRunReport:
        repository = (
            await session.execute(
                select(Repository).where(
                    Repository.id == repository_id,
                    Repository.organization_id == organization_id,
                )
            )
        ).scalar_one_or_none()
        if repository is None:
            raise IndexPermanentError("repository_not_found")
        if repository.repository_status != "active":
            raise IndexPermanentError("repository_inactive")

        installation = await session.get(GitHubInstallation, repository.github_installation_id)
        if (
            installation is None
            or installation.organization_id != organization_id
            or installation.installation_status != "active"
        ):
            raise IndexPermanentError("installation_not_active")

        client = await self._client_for(installation.github_installation_id)
        try:
            try:
                head = await client.get_branch_head(repository.full_name, repository.default_branch)
                tree = await client.get_repository_tree(repository.full_name, head.tree_sha)
                if tree.truncated:
                    raise IndexPermanentError("repository_tree_truncated")

                entries = sorted(
                    (
                        entry
                        for entry in tree.entries
                        if entry.entry_type == "blob" and is_indexable_path(entry.path)
                    ),
                    key=lambda entry: entry.path,
                )
                report = IndexRunReport(files_seen=len(entries), commit_sha=head.commit_sha)
                report.files_skipped += len(tree.entries) - len(entries)

                selected = entries[: self._max_files]
                report.files_skipped += max(0, len(entries) - len(selected))
                selected_by_path = {entry.path: entry for entry in selected}

                # Existing chunks grouped by file for incremental comparison.
                existing_rows = (
                    await session.execute(
                        select(
                            CodeChunk.file_path,
                            CodeChunk.blob_sha,
                            func.count(),
                        )
                        .where(
                            CodeChunk.organization_id == organization_id,
                            CodeChunk.repository_id == repository_id,
                        )
                        .group_by(CodeChunk.file_path, CodeChunk.blob_sha)
                    )
                ).all()
                existing_by_path: dict[str, list[tuple[str | None, int]]] = {}
                all_existing_paths: set[str] = set()
                for file_path, blob_sha, count in existing_rows:
                    all_existing_paths.add(file_path)
                    existing_by_path.setdefault(file_path, []).append((blob_sha, int(count)))

                def is_unchanged(path: str, blob_sha: str) -> bool:
                    groups = existing_by_path.get(path) or []
                    return (
                        len(groups) == 1
                        and groups[0][0] == blob_sha
                        and groups[0][1] > 0
                    )

                desired_paths: set[str] = set()
                changed_entries = []
                for entry in selected:
                    if entry.size is not None and entry.size > self._max_file_bytes:
                        report.files_skipped += 1
                        continue
                    if entry.size is None:
                        report.files_skipped += 1
                        continue
                    if is_unchanged(entry.path, entry.sha):
                        report.files_unchanged += 1
                        desired_paths.add(entry.path)
                    else:
                        changed_entries.append(entry)

                # Fetch and decode changed files; binary/non-UTF8 files are
                # skipped (and removed from desired_paths so old chunks go).
                decoded: list[tuple[str, str, str]] = []  # (path, blob_sha, text)
                for entry in changed_entries:
                    try:
                        text = await client.get_blob_text(repository.full_name, entry.sha)
                    except Exception as exc:  # noqa: BLE001 - mapped below
                        raise self._map_github_error(exc) from exc
                    if text is None:
                        report.files_skipped += 1
                        continue
                    decoded.append((entry.path, entry.sha, text))
                    desired_paths.add(entry.path)
            except IndexingError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise self._map_github_error(exc) from exc
        finally:
            await client.aclose()

        # Build chunks for changed files and embed only those chunks.
        pending: list[tuple[str, str, object]] = []  # (path, blob_sha, ChunkData)
        for path, blob_sha, text in decoded:
            for chunk in chunk_file(
                path,
                text,
                max_chars=self._chunk_max_chars,
                overlap_chars=self._chunk_overlap_chars,
            ):
                pending.append((path, blob_sha, chunk))
        vectors = await self._embed([chunk.content for _, _, chunk in pending])

        # Delete chunks for changed files, then removed/skipped files.
        changed_paths = [path for path, _, _ in decoded]
        if changed_paths:
            result = await session.execute(
                delete(CodeChunk).where(
                    CodeChunk.organization_id == organization_id,
                    CodeChunk.repository_id == repository_id,
                    CodeChunk.file_path.in_(changed_paths),
                )
            )
            report.chunks_deleted += int(result.rowcount or 0)
        stale_paths = sorted(all_existing_paths - desired_paths)
        if stale_paths:
            result = await session.execute(
                delete(CodeChunk).where(
                    CodeChunk.organization_id == organization_id,
                    CodeChunk.repository_id == repository_id,
                    CodeChunk.file_path.in_(stale_paths),
                )
            )
            report.chunks_deleted += int(result.rowcount or 0)
            report.files_removed = len(stale_paths)

        now = datetime.now(UTC)
        for (path, blob_sha, chunk), vector in zip(pending, vectors, strict=True):
            session.add(
                CodeChunk(
                    organization_id=organization_id,
                    repository_id=repository_id,
                    file_path=path,
                    language=chunk.language,
                    chunk_index=chunk.chunk_index,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    symbol=chunk.symbol,
                    content=chunk.content,
                    content_hash=chunk.content_hash,
                    char_count=chunk.char_count,
                    blob_sha=blob_sha,
                    commit_sha=head.commit_sha,
                    embedding=vector,
                )
            )
            report.chunks_written += 1
        report.files_indexed = len(decoded)

        await session.flush()

        total_chunks = int(
            (
                await session.execute(
                    select(func.count()).select_from(CodeChunk).where(
                        CodeChunk.organization_id == organization_id,
                        CodeChunk.repository_id == repository_id,
                    )
                )
            ).scalar_one()
        )
        index_row = (
            await session.execute(
                select(RepositoryIndex).where(
                    RepositoryIndex.repository_id == repository_id,
                    RepositoryIndex.organization_id == organization_id,
                )
            )
        ).scalar_one_or_none()
        if index_row is None:
            index_row = RepositoryIndex(
                organization_id=organization_id,
                repository_id=repository_id,
                index_status="ready",
            )
            session.add(index_row)
        index_row.index_commit_sha = head.commit_sha
        index_row.embedding_model = self._embeddings.model_name
        index_row.embedding_dimensions = self._embeddings.dimensions
        index_row.file_count = len(desired_paths)
        index_row.chunk_count = total_chunks
        index_row.last_indexed_at = now
        index_row.last_error = None
        await session.flush()

        logger.info(
            "rag.index_complete",
            organization_id=str(organization_id),
            repository_id=str(repository_id),
            files_seen=report.files_seen,
            files_indexed=report.files_indexed,
            files_unchanged=report.files_unchanged,
            files_skipped=report.files_skipped,
            files_removed=report.files_removed,
            chunks_written=report.chunks_written,
            chunks_deleted=report.chunks_deleted,
            duration_ms=round(report.duration_seconds * 1000, 2),
        )
        return report


__all__ = [
    "IndexPermanentError",
    "IndexRunReport",
    "IndexTransientError",
    "IndexingError",
    "RepositoryIndexService",
]
