"""pull requests

Revision ID: 0ffbf9ba4f49
Revises: a720e96e8053
Create Date: 2026-12-14

Adds the `pull_requests` table for Task 2 PR webhook handling and the
(id, organization_id) unique key on repositories that the tenant-consistent
composite foreign key needs.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0ffbf9ba4f49'
down_revision: Union[str, Sequence[str], None] = 'a720e96e8053'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint('uq_repository_id_org', 'repositories', ['id', 'organization_id'])
    op.create_table('pull_requests',
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('repository_id', sa.UUID(), nullable=False),
    sa.Column('github_pr_id', sa.String(length=255), nullable=False),
    sa.Column('github_pr_number', sa.BigInteger(), nullable=False),
    sa.Column('title', sa.String(length=1024), nullable=False),
    sa.Column('body', sa.Text(), nullable=True),
    sa.Column('pr_state', sa.String(length=50), nullable=False),
    sa.Column('merged', sa.Boolean(), nullable=False),
    sa.Column('draft', sa.Boolean(), nullable=False),
    sa.Column('head_branch', sa.String(length=512), nullable=False),
    sa.Column('base_branch', sa.String(length=512), nullable=False),
    sa.Column('head_sha', sa.String(length=64), nullable=False),
    sa.Column('base_sha', sa.String(length=64), nullable=True),
    sa.Column('author_login', sa.String(length=255), nullable=True),
    sa.Column('author_github_id', sa.BigInteger(), nullable=True),
    sa.Column('html_url', sa.String(length=1024), nullable=True),
    sa.Column('payload', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('last_delivery_id', sa.String(length=255), nullable=True),
    sa.Column('github_created_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('github_updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('github_closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('github_merged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['repository_id', 'organization_id'], ['repositories.id', 'repositories.organization_id'], name='fk_pull_request_repository_tenant_consistent'),
    sa.CheckConstraint("pr_state IN ('open','closed')", name='ck_pull_request_state'),
    sa.CheckConstraint('github_pr_number >= 1', name='ck_pull_request_number_positive'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('github_pr_id', name='uq_pull_request_github_pr_id'),
    sa.UniqueConstraint('repository_id', 'github_pr_number', name='uq_pull_request_repo_number')
    )
    op.create_index('ix_pull_requests_org_state', 'pull_requests', ['organization_id', 'pr_state', 'updated_at'], unique=False)
    op.create_index('ix_pull_requests_repo_state', 'pull_requests', ['repository_id', 'pr_state', 'updated_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_pull_requests_repo_state', table_name='pull_requests')
    op.drop_index('ix_pull_requests_org_state', table_name='pull_requests')
    op.drop_table('pull_requests')
    op.drop_constraint('uq_repository_id_org', 'repositories', type_='unique')
