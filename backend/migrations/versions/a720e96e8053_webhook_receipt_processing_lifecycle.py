"""webhook receipt processing lifecycle

Revision ID: a720e96e8053
Revises: ba908f86b954
Create Date: 2026-12-13

Adds the Task 3.4 background-processing columns to github_webhook_receipts:
attempt counters, bounded last error, retry/lease timestamps, status and
counter check constraints, and indexes for worker polling and stale-lease
recovery. Existing rows keep status 'received' and get attempt_count=0,
max_attempts=5 (the shipped default; the worker writes its configured
value onto the row at claim time). The unique delivery ID is unchanged.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'a720e96e8053'
down_revision: Union[str, Sequence[str], None] = 'ba908f86b954'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('github_webhook_receipts', sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('github_webhook_receipts', sa.Column('max_attempts', sa.Integer(), server_default='5', nullable=False))
    op.add_column('github_webhook_receipts', sa.Column('last_error', sa.String(length=1000), nullable=True))
    op.add_column('github_webhook_receipts', sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('github_webhook_receipts', sa.Column('processing_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('github_webhook_receipts', sa.Column('last_attempt_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('github_webhook_receipts', sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('github_webhook_receipts', sa.Column('claimed_by', sa.String(length=255), nullable=True))
    op.add_column('github_webhook_receipts', sa.Column('claim_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint('ck_github_webhook_receipts_status', 'github_webhook_receipts', "processing_status IN ('received','processing','retry','completed','failed','ignored')")
    op.create_check_constraint('ck_github_webhook_receipts_attempt_count', 'github_webhook_receipts', 'attempt_count >= 0')
    op.create_check_constraint('ck_github_webhook_receipts_max_attempts', 'github_webhook_receipts', 'max_attempts >= 1')
    op.create_index('ix_github_webhook_receipts_pending_poll', 'github_webhook_receipts', ['processing_status', 'next_retry_at', 'created_at'], unique=False)
    op.create_index('ix_github_webhook_receipts_claim_expiry', 'github_webhook_receipts', ['processing_status', 'claim_expires_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_github_webhook_receipts_claim_expiry', table_name='github_webhook_receipts')
    op.drop_index('ix_github_webhook_receipts_pending_poll', table_name='github_webhook_receipts')
    op.drop_constraint('ck_github_webhook_receipts_max_attempts', 'github_webhook_receipts', type_='check')
    op.drop_constraint('ck_github_webhook_receipts_attempt_count', 'github_webhook_receipts', type_='check')
    op.drop_constraint('ck_github_webhook_receipts_status', 'github_webhook_receipts', type_='check')
    op.drop_column('github_webhook_receipts', 'claim_expires_at')
    op.drop_column('github_webhook_receipts', 'claimed_by')
    op.drop_column('github_webhook_receipts', 'completed_at')
    op.drop_column('github_webhook_receipts', 'last_attempt_at')
    op.drop_column('github_webhook_receipts', 'processing_started_at')
    op.drop_column('github_webhook_receipts', 'next_retry_at')
    op.drop_column('github_webhook_receipts', 'last_error')
    op.drop_column('github_webhook_receipts', 'max_attempts')
    op.drop_column('github_webhook_receipts', 'attempt_count')
