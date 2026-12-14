"""ai reviews

Revision ID: f9015c77d9c3
Revises: 83dc7ff2e7d8
Create Date: 2026-12-14

Adds pull_request_reviews and review_findings for Task 4 AI review
engine, with tenant-consistent composite foreign keys and one review
per (pull request, reviewed commit, prompt version).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f9015c77d9c3'
down_revision: Union[str, Sequence[str], None] = '83dc7ff2e7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('pull_request_reviews',
    sa.Column('pull_request_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('reviewed_commit_sha', sa.String(length=64), nullable=False),
    sa.Column('provider_name', sa.String(length=100), nullable=False),
    sa.Column('model_name', sa.String(length=200), nullable=False),
    sa.Column('prompt_version', sa.String(length=50), nullable=False),
    sa.Column('review_status', sa.String(length=50), server_default='completed', nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('finding_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('files_reviewed', sa.Integer(), server_default='0', nullable=False),
    sa.Column('files_skipped', sa.Integer(), server_default='0', nullable=False),
    sa.Column('attempt_count', sa.Integer(), server_default='1', nullable=False),
    sa.Column('failure_reason', sa.String(length=255), nullable=True),
    sa.Column('raw_output', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("review_status IN ('completed','failed')", name='ck_pull_request_review_status'),
    sa.CheckConstraint('finding_count >= 0', name='ck_pull_request_review_finding_count'),
    sa.CheckConstraint('attempt_count >= 0', name='ck_pull_request_review_attempt_count'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['pull_request_id', 'organization_id'], ['pull_requests.id', 'pull_requests.organization_id'], name='fk_pull_request_review_pr_tenant_consistent'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'organization_id', name='uq_pull_request_review_id_org'),
    sa.UniqueConstraint('pull_request_id', 'reviewed_commit_sha', 'prompt_version', name='uq_pull_request_review_commit')
    )
    op.create_index('ix_pull_request_reviews_org_created', 'pull_request_reviews', ['organization_id', 'created_at'], unique=False)
    op.create_index('ix_pull_request_reviews_pr_commit', 'pull_request_reviews', ['pull_request_id', 'reviewed_commit_sha'], unique=False)
    op.create_table('review_findings',
    sa.Column('review_id', sa.UUID(), nullable=False),
    sa.Column('pull_request_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('repository_id', sa.UUID(), nullable=False),
    sa.Column('reviewed_commit_sha', sa.String(length=64), nullable=False),
    sa.Column('filename', sa.String(length=1024), nullable=False),
    sa.Column('line_start', sa.BigInteger(), nullable=True),
    sa.Column('line_end', sa.BigInteger(), nullable=True),
    sa.Column('severity', sa.String(length=50), nullable=False),
    sa.Column('category', sa.String(length=100), nullable=False),
    sa.Column('title', sa.String(length=512), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=False),
    sa.Column('evidence', sa.Text(), nullable=True),
    sa.Column('suggested_fix', sa.Text(), nullable=True),
    sa.Column('confidence', sa.Integer(), nullable=False),
    sa.Column('finding_status', sa.String(length=50), server_default='open', nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("severity IN ('critical','high','medium','low','info')", name='ck_review_finding_severity'),
    sa.CheckConstraint("category IN ('security','logic','null_handling','error_handling','performance','resource_handling','regression','maintainability')", name='ck_review_finding_category'),
    sa.CheckConstraint("finding_status IN ('open','acknowledged','resolved','dismissed')", name='ck_review_finding_status'),
    sa.CheckConstraint('confidence >= 0 AND confidence <= 100', name='ck_review_finding_confidence'),
    sa.CheckConstraint('line_start IS NULL OR line_start >= 1', name='ck_review_finding_line_start'),
    sa.CheckConstraint('line_end IS NULL OR line_end >= 1', name='ck_review_finding_line_end'),
    sa.CheckConstraint('line_start IS NULL OR line_end IS NULL OR line_end >= line_start', name='ck_review_finding_line_range'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['pull_request_id'], ['pull_requests.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['repository_id'], ['repositories.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['review_id', 'organization_id'], ['pull_request_reviews.id', 'pull_request_reviews.organization_id'], name='fk_review_finding_review_tenant_consistent'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_review_findings_org_status', 'review_findings', ['organization_id', 'finding_status'], unique=False)
    op.create_index('ix_review_findings_pr_commit', 'review_findings', ['pull_request_id', 'reviewed_commit_sha'], unique=False)
    op.create_index('ix_review_findings_review', 'review_findings', ['review_id', 'severity'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_review_findings_review', table_name='review_findings')
    op.drop_index('ix_review_findings_pr_commit', table_name='review_findings')
    op.drop_index('ix_review_findings_org_status', table_name='review_findings')
    op.drop_table('review_findings')
    op.drop_index('ix_pull_request_reviews_pr_commit', table_name='pull_request_reviews')
    op.drop_index('ix_pull_request_reviews_org_created', table_name='pull_request_reviews')
    op.drop_table('pull_request_reviews')
