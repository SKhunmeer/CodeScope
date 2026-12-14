"""github webhook receipts

Revision ID: ba908f86b954
Revises: cecb71d09e8a
Create Date: 2026-12-13

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'ba908f86b954'
down_revision: Union[str, Sequence[str], None] = 'cecb71d09e8a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('github_webhook_receipts',
    sa.Column('github_delivery_id', sa.String(length=255), nullable=False),
    sa.Column('event_type', sa.String(length=100), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('payload_size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('github_installation_id', sa.BigInteger(), nullable=True),
    sa.Column('processing_status', sa.String(length=50), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('github_delivery_id', name='uq_github_webhook_receipt_delivery_id')
    )
    op.create_index('ix_github_webhook_receipts_event_created', 'github_webhook_receipts', ['event_type', 'created_at'], unique=False)
    op.create_index('ix_github_webhook_receipts_installation', 'github_webhook_receipts', ['github_installation_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_github_webhook_receipts_installation', table_name='github_webhook_receipts')
    op.drop_index('ix_github_webhook_receipts_event_created', table_name='github_webhook_receipts')
    op.drop_table('github_webhook_receipts')
