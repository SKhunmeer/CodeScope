"""GitHub webhook ingestion endpoint.

POST /webhooks/github

Order of checks (security-critical):
1. Read the raw body with a size cap (413 when exceeded). Content-Length
   is never trusted alone; bytes are counted as they stream in.
2. Verify X-Hub-Signature-256 against the exact raw bytes (401 on a bad
   signature, 500 when the secret is not configured). No payload is
   parsed or stored before this passes.
3. Require X-GitHub-Delivery and X-GitHub-Event (400 when missing).
4. Parse and validate the JSON body (400 when malformed).
5. Store the receipt. First delivery -> 202, redelivery -> 200 with
   ``duplicate: true`` and the original receipt ID.

The endpoint only stores the receipt. Processing (dispatch by event
type) is a later step and must call the installation lifecycle service
rather than guessing an organization from the payload.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.api.v1.webhook_schemas import WebhookIngestRequest, WebhookReceiptResponse
from codescope.config import Settings
from codescope.infrastructure.database.engine import get_async_session
from codescope.integrations.github.webhook_signature import (
    WebhookConfigError,
    WebhookSignatureError,
    verify_webhook_signature,
)
from codescope.observability.logging import get_logger
from codescope.services.github_webhook_errors import (
    InvalidWebhookPayloadError,
    WebhookBodyTooLargeError,
)
from codescope.services.github_webhook_ingestion import (
    GitHubWebhookIngestionService,
    extract_github_installation_id,
    parse_webhook_payload,
)

logger = get_logger(__name__)

router = APIRouter(tags=["github-webhooks"])

_MAX_DELIVERY_ID_LENGTH = 255
_MAX_EVENT_TYPE_LENGTH = 100


async def _read_body_with_limit(request: Request, max_bytes: int) -> bytes:
    """Read the request body, aborting as soon as the limit is exceeded."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > max_bytes:
            raise WebhookBodyTooLargeError("webhook body exceeds maximum size")
    return bytes(body)


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.post(
    "/webhooks/github",
    response_model=WebhookReceiptResponse,
    summary="Receive a GitHub webhook delivery",
    responses={
        202: {"description": "Delivery stored for later processing"},
        200: {"description": "Delivery was already stored (duplicate)"},
        400: {"description": "Missing headers or malformed JSON body"},
        401: {"description": "Missing or invalid webhook signature"},
        413: {"description": "Request body too large"},
        500: {"description": "Webhook secret is not configured"},
    },
)
async def receive_github_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_async_session)],
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
    x_github_delivery: Annotated[str | None, Header(alias="X-GitHub-Delivery")] = None,
    x_github_event: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
) -> JSONResponse:
    settings = _get_settings(request)

    # 1. Body, with a hard size cap counted as bytes arrive.
    try:
        raw_body = await _read_body_with_limit(request, settings.github_webhook_max_body_bytes)
    except WebhookBodyTooLargeError as exc:
        raise HTTPException(status_code=413, detail="webhook body exceeds maximum size") from exc

    # 2. Signature first. Nothing is parsed or stored before this passes.
    try:
        verify_webhook_signature(
            settings.github_webhook_secret, raw_body, x_hub_signature_256
        )
    except WebhookConfigError as exc:
        logger.error("github.webhook_secret_not_configured", path=request.url.path)
        raise HTTPException(status_code=500, detail="webhook secret is not configured") from exc
    except WebhookSignatureError as exc:
        logger.warning(
            "github.webhook_signature_rejected",
            path=request.url.path,
            reason=str(exc),
        )
        raise HTTPException(status_code=401, detail="invalid webhook signature") from exc

    # 3. Required delivery headers.
    delivery_id = (x_github_delivery or "").strip()
    event_type = (x_github_event or "").strip()
    if not delivery_id or len(delivery_id) > _MAX_DELIVERY_ID_LENGTH:
        raise HTTPException(status_code=400, detail="missing or invalid X-GitHub-Delivery header")
    if not event_type or len(event_type) > _MAX_EVENT_TYPE_LENGTH:
        raise HTTPException(status_code=400, detail="missing or invalid X-GitHub-Event header")

    # 4. JSON validation (object only).
    try:
        payload = parse_webhook_payload(raw_body)
    except InvalidWebhookPayloadError as exc:
        raise HTTPException(status_code=400, detail="malformed webhook payload") from exc

    ingest_request = WebhookIngestRequest(
        delivery_id=delivery_id,
        event_type=event_type,
        payload=payload,
        payload_size_bytes=len(raw_body),
        github_installation_id=extract_github_installation_id(payload),
    )

    # 5. Durable, idempotent storage. The session dependency commits on
    #    success and rolls back on error.
    result = await GitHubWebhookIngestionService().ingest(session, ingest_request)
    receipt = result.receipt
    body = WebhookReceiptResponse(
        receipt_id=receipt.id,
        github_delivery_id=receipt.github_delivery_id,
        event_type=receipt.event_type,
        processing_status=receipt.processing_status,
        duplicate=not result.created,
    )
    # 202 for a newly stored delivery, 200 for an already-stored redelivery.
    return JSONResponse(
        status_code=202 if result.created else 200,
        content=body.model_dump(mode="json"),
    )
