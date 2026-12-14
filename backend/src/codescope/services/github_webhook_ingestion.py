"""GitHub webhook ingestion service.

Stores one verified delivery per ``X-GitHub-Delivery`` ID in
``github_webhook_receipts``. Rules that keep this safe:

- The JSON body must parse to an object before anything is stored.
- The delivery ID is unique in the database. A redelivery (same ID)
  returns the existing receipt with ``created=False`` instead of
  inserting a second row or failing. The insert runs inside a savepoint
  so a duplicate rolls back alone and never poisons the caller's
  transaction.
- Only a raw GitHub installation ID is copied from the payload (when it
  is a positive integer). No organization is guessed and no association
  is created here. That decision belongs to the later processing step,
  through the installation lifecycle service.
- The caller owns the transaction: flush here, commit in the caller
  (the session dependency commits after a successful request).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.api.v1.webhook_schemas import WebhookIngestRequest
from codescope.infrastructure.database.models.github_webhook_receipt import (
    STATUS_RECEIVED,
    GitHubWebhookReceipt,
)
from codescope.observability.logging import get_logger
from codescope.services.github_webhook_errors import InvalidWebhookPayloadError

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class IngestionResult:
    receipt: GitHubWebhookReceipt
    created: bool


def parse_webhook_payload(raw_body: bytes) -> dict[str, Any]:
    """Parse the raw body as a JSON object.

    Raises InvalidWebhookPayloadError for empty input, invalid JSON, or
    a JSON value that is not an object. The message never includes the
    body itself.
    """
    if not raw_body:
        raise InvalidWebhookPayloadError("webhook body is empty")
    try:
        parsed = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidWebhookPayloadError("webhook body is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidWebhookPayloadError("webhook payload must be a JSON object")
    return parsed


def extract_github_installation_id(payload: dict[str, Any]) -> int | None:
    """Return payload.installation.id when it is a positive integer."""
    installation = payload.get("installation")
    if not isinstance(installation, dict):
        return None
    value = installation.get("id")
    # bool is a subclass of int; a JSON true/false is not an installation ID.
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


async def get_receipt_by_delivery_id(
    session: AsyncSession, *, delivery_id: str
) -> GitHubWebhookReceipt | None:
    stmt = select(GitHubWebhookReceipt).where(
        GitHubWebhookReceipt.github_delivery_id == delivery_id
    )
    res = await session.execute(stmt)
    return res.scalar_one_or_none()


class GitHubWebhookIngestionService:
    """Store verified webhook deliveries exactly once each."""

    async def ingest(
        self, session: AsyncSession, request: WebhookIngestRequest
    ) -> IngestionResult:
        """Store a delivery, or return the existing receipt for a redelivery.

        The caller must commit.
        """
        receipt = GitHubWebhookReceipt(
            github_delivery_id=request.delivery_id,
            event_type=request.event_type,
            payload=request.payload,
            payload_size_bytes=request.payload_size_bytes,
            github_installation_id=request.github_installation_id,
            processing_status=STATUS_RECEIVED,
        )
        try:
            async with session.begin_nested():
                session.add(receipt)
                await session.flush()
        except IntegrityError:
            # Unique delivery ID hit: this delivery was stored before.
            # The savepoint rollback above cleared the failed insert;
            # load the original receipt and report it as a duplicate.
            existing = await get_receipt_by_delivery_id(
                session, delivery_id=request.delivery_id
            )
            if existing is None:
                raise
            logger.info(
                "github.webhook_duplicate_delivery",
                github_delivery_id=request.delivery_id,
                event_type=request.event_type,
            )
            return IngestionResult(receipt=existing, created=False)

        logger.info(
            "github.webhook_received",
            receipt_id=str(receipt.id),
            github_delivery_id=request.delivery_id,
            event_type=request.event_type,
            github_installation_id=request.github_installation_id,
            payload_size_bytes=request.payload_size_bytes,
        )
        return IngestionResult(receipt=receipt, created=True)


__all__ = [
    "GitHubWebhookIngestionService",
    "IngestionResult",
    "extract_github_installation_id",
    "get_receipt_by_delivery_id",
    "parse_webhook_payload",
]
