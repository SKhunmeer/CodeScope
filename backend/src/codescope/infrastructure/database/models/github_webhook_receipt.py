"""GitHubWebhookReceipt model.

Stores one row per verified GitHub webhook delivery. The GitHub delivery
ID is unique, so a redelivered event can never create a second row: the
ingestion service returns the existing receipt instead (idempotency).

Task 3.4 adds the background processing lifecycle on the same row:
received -> processing -> completed, processing -> retry (bounded
exponential backoff), processing -> failed (permanent failure or attempt
exhaustion), received -> ignored (unsupported event or installation this
CodeScope deployment has no association for). Claims use a worker lease
(``claimed_by`` / ``claim_expires_at``) so a crashed worker's row becomes
eligible again after the lease expires; PostgreSQL claiming uses
``SELECT ... FOR UPDATE SKIP LOCKED`` (see the receipt store).

No organization is stored at receipt time. Which organization an event
belongs to is resolved only from the trusted ``github_installations``
row at processing time. That step never guesses an organization from a
bare event payload and never creates an association from one.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

# Processing lifecycle (stored lowercase, like the original "received").
STATUS_RECEIVED = "received"
STATUS_PROCESSING = "processing"
STATUS_RETRY = "retry"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_IGNORED = "ignored"

ALL_STATUSES = (
    STATUS_RECEIVED,
    STATUS_PROCESSING,
    STATUS_RETRY,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_IGNORED,
)
TERMINAL_STATUSES = frozenset({STATUS_COMPLETED, STATUS_FAILED, STATUS_IGNORED})

# Shipped default; the worker writes the configured value onto the row at
# claim time (see services/webhook_receipt_store.py).
DEFAULT_MAX_ATTEMPTS = 5


class GitHubWebhookReceipt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A verified GitHub webhook delivery, stored before processing."""

    __tablename__ = "github_webhook_receipts"
    __table_args__ = (
        UniqueConstraint("github_delivery_id", name="uq_github_webhook_receipt_delivery_id"),
        Index("ix_github_webhook_receipts_event_created", "event_type", "created_at"),
        Index("ix_github_webhook_receipts_installation", "github_installation_id"),
        # Worker polling: eligible rows by status and retry time, and stuck
        # processing rows by lease expiry (stale recovery).
        Index(
            "ix_github_webhook_receipts_pending_poll",
            "processing_status",
            "next_retry_at",
            "created_at",
        ),
        Index(
            "ix_github_webhook_receipts_claim_expiry",
            "processing_status",
            "claim_expires_at",
        ),
        CheckConstraint(
            "processing_status IN "
            "('received','processing','retry','completed','failed','ignored')",
            name="ck_github_webhook_receipts_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_github_webhook_receipts_attempt_count"),
        CheckConstraint("max_attempts >= 1", name="ck_github_webhook_receipts_max_attempts"),
    )

    github_delivery_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    # JSON with a JSONB variant on PostgreSQL; plain JSON elsewhere (tests).
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False
    )
    payload_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # GitHub installation ID from the payload, when present. Raw GitHub ID,
    # not a foreign key: events for installations we have no row for yet
    # are still stored as receipts.
    github_installation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default=STATUS_RECEIVED
    )
    # --- Processing lifecycle (Task 3.4) --- #
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_MAX_ATTEMPTS, server_default=str(DEFAULT_MAX_ATTEMPTS)
    )
    # Bounded, sanitized error text (exception type + short message). Never
    # holds the webhook secret, signatures, tokens, or raw payload data.
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Worker lease: who claimed this row and until when. Expired leases on
    # 'processing' rows make the row eligible for claiming again.
    claimed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
