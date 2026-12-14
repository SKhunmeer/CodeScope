"""review publications (Task 5)

Revision ID: a1b2c3d4e5f6
Revises: f9015c77d9c3
Create Date: 2026-12-14

Adds pull_request_review_publications (one durable publishing row per
AI review, unique on review_id) and per-finding inline publishing state
on review_findings. Downgrade drops only the new table and columns.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'f9015c77d9c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('review_findings', sa.Column('inline_status', sa.String(length=50), server_default='pending', nullable=False))
    op.add_column('review_findings', sa.Column('inline_reason', sa.String(length=255), nullable=True))
    op.add_column('review_findings', sa.Column('github_comment_id', sa.BigInteger(), nullable=True))
    op.create_check_constraint('ck_review_finding_inline_status', 'review_findings', "inline_status IN ('pending','published_inline','summary_only','not_attempted')")
    op.create_table('pull_request_review_publications',
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('repository_id', sa.UUID(), nullable=False),
    sa.Column('pull_request_id', sa.UUID(), nullable=False),
    sa.Column('review_id', sa.UUID(), nullable=False),
    sa.Column('reviewed_commit_sha', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=50), server_default='pending', nullable=False),
    sa.Column('github_review_id', sa.BigInteger(), nullable=True),
    sa.Column('github_review_url', sa.String(length=1024), nullable=True),
    sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('max_attempts', sa.Integer(), server_default='5', nullable=False),
    sa.Column('claimed_by', sa.String(length=255), nullable=True),
    sa.Column('claim_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failure_reason', sa.String(length=255), nullable=True),
    sa.Column('summary_only', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("attempt_count >= 0", name='ck_publication_attempt_count'),
    sa.CheckConstraint("max_attempts >= 1", name='ck_publication_max_attempts'),
    sa.CheckConstraint("status IN ('pending','publishing','reconciling','partially_published','published','retry','failed','superseded')", name='ck_pull_request_review_publication_status'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['pull_request_id', 'organization_id'], ['pull_requests.id', 'pull_requests.organization_id'], name='fk_publication_pr_tenant_consistent'),
    sa.ForeignKeyConstraint(['repository_id', 'organization_id'], ['repositories.id', 'repositories.organization_id'], name='fk_publication_repository_tenant_consistent'),
    sa.ForeignKeyConstraint(['review_id', 'organization_id'], ['pull_request_reviews.id', 'pull_request_reviews.organization_id'], name='fk_publication_review_tenant_consistent'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('github_review_id', name='uq_pull_request_review_publication_github_review'),
    sa.UniqueConstraint('id', 'organization_id', name='uq_pull_request_review_publication_id_org'),
    sa.UniqueConstraint('review_id', name='uq_pull_request_review_publication_review')
    )
    op.create_index('ix_publications_claim_expiry', 'pull_request_review_publications', ['status', 'claim_expires_at'], unique=False)
    op.create_index('ix_publications_org_status', 'pull_request_review_publications', ['organization_id', 'status', 'created_at'], unique=False)
    op.create_index('ix_publications_status_next_retry', 'pull_request_review_publications', ['status', 'next_retry_at', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_publications_status_next_retry', table_name='pull_request_review_publications')
    op.drop_index('ix_publications_org_status', table_name='pull_request_review_publications')
    op.drop_index('ix_publications_claim_expiry', table_name='pull_request_review_publications')
    op.drop_table('pull_request_review_publications')
    op.drop_constraint('ck_review_finding_inline_status', 'review_findings', type_='check')
    op.drop_column('review_findings', 'github_comment_id')
    op.drop_column('review_findings', 'inline_reason')
    op.drop_column('review_findings', 'inline_status')
