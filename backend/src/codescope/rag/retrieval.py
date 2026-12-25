"""Semantic retrieval over indexed repository chunks (Task 11).

Retrieval embeds the query text with the configured embedding provider,
then runs a pgvector cosine-distance query against ``code_chunks``. The
SQL always filters by BOTH ``organization_id`` and ``repository_id``, so
a review can only retrieve context from its own tenant's repository.

Results are bounded three ways: top-k, minimum cosine similarity
(``1 - cosine_distance``), and a total character budget for the prompt.
Retrieval failures are fail-open at the review layer: a review still runs
without context if retrieval or the embedding call fails, and the failure
is recorded as an error span.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.ai.embeddings import EmbeddingProvider
from codescope.ai.providers import (
    AIProviderError,
    AIProviderRateLimitError,
    AIProviderTransientError,
)
from codescope.infrastructure.database.models.repository_index import CodeChunk
from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_rag_retrieval

logger = get_logger(__name__)


class RetrievalError(Exception):
    """Retrieval failed. The review layer treats this as non-fatal."""

    def __init__(self, reason: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    file_path: str
    language: str | None
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    similarity: float
    content_hash: str

    def source_dict(self) -> dict[str, object]:
        """Bounded source metadata persisted on the review (no body)."""
        return {
            "chunk_id": str(self.chunk_id),
            "file_path": self.file_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "symbol": self.symbol,
            "similarity": round(self.similarity, 4),
        }


class RetrievalService:
    """Semantic search scoped to one tenant and one repository."""

    def __init__(
        self,
        embedding_provider: EmbeddingProvider,
        *,
        top_k: int = 8,
        min_similarity: float = 0.25,
        max_context_chars: int = 12000,
    ) -> None:
        self._provider = embedding_provider
        self._top_k = top_k
        self._min_similarity = min_similarity
        self._max_context_chars = max_context_chars

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    @property
    def model_name(self) -> str:
        return self._provider.model_name

    async def aclose(self) -> None:
        """Close the underlying embedding HTTP client during worker shutdown."""
        close = getattr(self._provider, "aclose", None)
        if close is not None:
            await close()

    async def retrieve(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        repository_id: uuid.UUID,
        query: str,
        top_k: int | None = None,
        min_similarity: float | None = None,
        max_context_chars: int | None = None,
    ) -> list[RetrievedChunk]:
        """Return the most similar chunks inside the tenant/repository scope."""
        text = (query or "").strip()
        if not text:
            return []
        k = max(1, top_k or self._top_k)
        threshold = self._min_similarity if min_similarity is None else min_similarity
        budget = self._max_context_chars if max_context_chars is None else max_context_chars

        started = time.monotonic()
        try:
            vectors = await self._provider.embed_texts([text])
        except AIProviderRateLimitError as exc:
            record_rag_retrieval("embedding_rate_limited", time.monotonic() - started)
            raise RetrievalError("embedding_rate_limited", retry_after_seconds=exc.retry_after_seconds) from exc
        except AIProviderTransientError as exc:
            record_rag_retrieval("embedding_transient_error", time.monotonic() - started)
            raise RetrievalError("embedding_transient_error") from exc
        except AIProviderError as exc:
            record_rag_retrieval("embedding_error", time.monotonic() - started)
            raise RetrievalError("embedding_error") from exc
        if len(vectors) != 1 or len(vectors[0]) != self._provider.dimensions:
            record_rag_retrieval("embedding_invalid", time.monotonic() - started)
            raise RetrievalError("embedding_invalid")
        query_vector = vectors[0]

        dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
        if dialect != "postgresql":
            record_rag_retrieval("unsupported_dialect", time.monotonic() - started)
            raise RetrievalError("unsupported_dialect")

        distance = CodeChunk.embedding.cosine_distance(query_vector)
        stmt = (
            select(CodeChunk, distance.label("distance"))
            .where(
                CodeChunk.organization_id == organization_id,
                CodeChunk.repository_id == repository_id,
                distance <= (1.0 - threshold),
            )
            .order_by(distance.asc(), CodeChunk.file_path.asc(), CodeChunk.chunk_index.asc())
            .limit(k)
        )
        rows = (await session.execute(stmt)).all()

        results: list[RetrievedChunk] = []
        used_chars = 0
        for chunk, raw_distance in rows:
            content = chunk.content
            if used_chars + len(content) > budget:
                if used_chars == 0:
                    # Always allow a clipped first chunk so one large chunk
                    # does not silently drop all context.
                    content = content[:budget]
                else:
                    continue
            similarity = max(0.0, min(1.0, 1.0 - float(raw_distance)))
            results.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    file_path=chunk.file_path,
                    language=chunk.language,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    symbol=chunk.symbol,
                    content=content,
                    similarity=similarity,
                    content_hash=chunk.content_hash,
                )
            )
            used_chars += len(content)

        elapsed = time.monotonic() - started
        record_rag_retrieval(
            "ok",
            elapsed,
            chunks=len(results),
            similarities=[chunk.similarity for chunk in results],
        )
        logger.info(
            "rag.retrieval_complete",
            organization_id=str(organization_id),
            repository_id=str(repository_id),
            top_k=k,
            results=len(results),
            min_similarity=threshold,
            duration_ms=round(elapsed * 1000, 2),
        )
        return results


__all__ = ["RetrievalError", "RetrievalService", "RetrievedChunk"]
