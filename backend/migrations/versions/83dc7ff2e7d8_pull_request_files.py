"""pull request files

Revision ID: 83dc7ff2e7d8
Revises: 0ffbf9ba4f49
Create Date: 2026-12-14

Adds the `pull_request_files` table for Task 3 PR data ingestion, the
(id, organization_id) unique key on pull_requests, and file sync-state
columns on pull_requests so partial or truncated ingestion is recorded
explicitly instead of being silently hidden.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '83dc7ff2e7d8'
down_revision: Union[str, Sequence[str], None] = '0ffbf9ba4f49'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint('uq_pull_request_id_org', 'pull_requests', ['id', 'organization_id'])
    op.add_column('pull_requests', sa.Column('files_sync_state', sa.String(length=50), server_default='pending', nullable=False))
    op.add_column('pull_requests', sa.Column('files_synced_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('pull_requests', sa.Column('files_synced_head_sha', sa.String(length=64), nullable=True))
    op.add_column('pull_requests', sa.Column('files_expected_total', sa.BigInteger(), nullable=True))
    op.add_column('pull_requests', sa.Column('files_stored_count', sa.Integer(), server_default='0', nullable=False))
    op.create_check_constraint('ck_pull_request_files_sync_state', 'pull_requests', "files_sync_state IN ('pending','complete','partial','truncated','failed')")
    op.create_table('pull_request_files',
    sa.Column('pull_request_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('filename', sa.String(length=1024), nullable=False),
    sa.Column('previous_filename', sa.String(length=1024), nullable=True),
    sa.Column('file_status', sa.String(length=50), nullable=False),
    sa.Column('additions', sa.BigInteger(), nullable=False),
    sa.Column('deletions', sa.BigInteger(), nullable=False),
    sa.Column('changes', sa.BigInteger(), nullable=False),
    sa.Column('patch', sa.Text(), nullable=True),
    sa.Column('patch_missing', sa.Boolean(), nullable=False),
    sa.Column('blob_sha', sa.String(length=64), nullable=True),
    sa.Column('commit_sha', sa.String(length=64), nullable=False),
    sa.Column('synced_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("file_status IN ('added','modified','removed','renamed')", name='ck_pull_request_file_status'),
    sa.CheckConstraint('additions >= 0', name='ck_pull_request_file_additions'),
    sa.CheckConstraint('deletions >= 0', name='ck_pull_request_file_deletions'),
    sa.CheckConstraint('changes >= 0', name='ck_pull_request_file_changes'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['pull_request_id', 'organization_id'], ['pull_requests.id', 'pull_requests.organization_id'], name='fk_pull_request_file_pr_tenant_consistent'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('pull_request_id', 'filename', name='uq_pull_request_file_path')
    )
    op.create_index('ix_pull_request_files_org_sync', 'pull_request_files', ['organization_id', 'synced_at'], unique=False)
    op.create_index('ix_pull_request_files_pr_status', 'pull_request_files', ['pull_request_id', 'file_status'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_pull_request_files_pr_status', table_name='pull_request_files')
    op.drop_index('ix_pull_request_files_org_sync', table_name='pull_request_files')
    op.drop_table('pull_request_files')
    op.drop_constraint('ck_pull_request_files_sync_state', 'pull_requests', type_='check')
    op.drop_column('pull_requests', 'files_stored_count')
    op.drop_column('pull_requests', 'files_expected_total')
    op.drop_column('pull_requests', 'files_synced_head_sha')
    op.drop_column('pull_requests', 'files_synced_at')
    op.drop_column('pull_requests', 'files_sync_state')
    op.drop_constraint('uq_pull_request_id_org', 'pull_requests', type_='unique')
