"""RAG storage: repository index state and code chunks (Task 11).

Two tenant-owned tables:

- ``repository_indexes`` is one row per repository. It carries the index
  status, the queue/lease fields the worker uses, and index counts.
- ``code_chunks`` stores one code chunk with its embedding vector. The
  vector column is pgvector ``vector(1536)`` on PostgreSQL and plain JSON
  text on SQLite unit tests (the vector search itself is PostgreSQL-only
  and covered by integration tests).

Tenant safety mirrors the rest of the schema: rows carry
``organization_id`` and reference the repository through a composite
foreign key ``(repository_id, organization_id)`` so a chunk can never
belong to another tenant's repository. Retrieval always filters on both
``organization_id`` and ``repository_id`` in SQL.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.organization import Organization
    from codescope.infrastructure.database.models.repository import Repository

# Fixed embedding dimension for this schema version (matches the migration).
EMBEDDING_DIMENSIONS = 1536

INDEX_PENDING = "pending"
INDEX_QUEUED = "queued"
INDEX_INDEXING = "indexing"
INDEX_READY = "ready"
INDEX_FAILED = "failed"

ALL_INDEX_STATUSES = (
    INDEX_PENDING,
    INDEX_QUEUED,
    INDEX_INDEXING,
    INDEX_READY,
    INDEX_FAILED,
)


class RepositoryIndex(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Index state and queue row for one repository."""

    __tablename__ = "repository_indexes"
    __table_args__ = (
        UniqueConstraint("repository_id", name="uq_repository_index_repository"),
        UniqueConstraint("id", "organization_id", name="uq_repository_index_id_org"),
        ForeignKeyConstraint(
            ["repository_id", "organization_id"],
            ["repositories.id", "repositories.organization_id"],
            name="fk_repository_index_repo_tenant_consistent",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "index_status IN ('pending','queued','indexing','ready','failed')",
            name="ck_repository_index_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_repository_index_attempt_count"),
        CheckConstraint("file_count >= 0", name="ck_repository_index_file_count"),
        CheckConstraint("chunk_count >= 0", name="ck_repository_index_chunk_count"),
        Index("ix_repository_indexes_org_status", "organization_id", "index_status"),
        Index("ix_repository_indexes_claim", "index_status", "next_retry_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    index_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default=INDEX_PENDING, server_default=INDEX_PENDING
    )
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    index_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    claimed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    repository: Mapped["Repository"] = relationship(foreign_keys=[repository_id])
    organization: Mapped["Organization"] = relationship(foreign_keys=[organization_id])


class CodeChunk(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One embedded code chunk of a repository file."""

    __tablename__ = "code_chunks"
    __table_args__ = (
        UniqueConstraint(
            "repository_id", "file_path", "chunk_index", name="uq_code_chunk_file_index"
        ),
        ForeignKeyConstraint(
            ["repository_id", "organization_id"],
            ["repositories.id", "repositories.organization_id"],
            name="fk_code_chunk_repo_tenant_consistent",
            ondelete="CASCADE",
        ),
        CheckConstraint("chunk_index >= 0", name="ck_code_chunk_index"),
        CheckConstraint("start_line >= 1", name="ck_code_chunk_start_line"),
        CheckConstraint("end_line >= start_line", name="ck_code_chunk_line_range"),
        CheckConstraint("char_count >= 0", name="ck_code_chunk_char_count"),
        Index("ix_code_chunks_org_repo", "organization_id", "repository_id"),
        Index("ix_code_chunks_repo_file", "repository_id", "file_path"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    language: Mapped[str | None] = mapped_column(String(50), nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_line: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_line: Mapped[int] = mapped_column(BigInteger, nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    blob_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS).with_variant(JSON(), "sqlite"),
        nullable=False,
    )

    repository: Mapped["Repository"] = relationship(foreign_keys=[repository_id])
    organization: Mapped["Organization"] = relationship(foreign_keys=[organization_id])


__all__ = [
    "ALL_INDEX_STATUSES",
    "CodeChunk",
    "EMBEDDING_DIMENSIONS",
    "INDEX_FAILED",
    "INDEX_INDEXING",
    "INDEX_PENDING",
    "INDEX_QUEUED",
    "INDEX_READY",
    "RepositoryIndex",
]
