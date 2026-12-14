"""Schemas for GitHub webhook ingestion.

The request schema is built by the endpoint after signature verification
and JSON parsing. The response schema is what the endpoint returns.
Neither schema ever carries the webhook secret or the signature value.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class WebhookIngestRequest(BaseModel):
    """Validated webhook delivery ready to store."""

    delivery_id: str = Field(min_length=1, max_length=255)
    event_type: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any]
    payload_size_bytes: int = Field(ge=0)
    github_installation_id: int | None = None


class WebhookReceiptResponse(BaseModel):
    """Response for a stored (or already stored) webhook delivery."""

    receipt_id: uuid.UUID
    github_delivery_id: str
    event_type: str
    processing_status: str
    duplicate: bool = False
