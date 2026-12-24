"""RAG storage: repository index state, code chunks, review RAG metadata.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-24

Adds:
- repository_indexes (one queue/status row per repository)
- code_chunks (file chunks with a pgvector vector(1536) embedding column)
- pull_request_reviews RAG metadata columns (rag_enabled, rag_chunk_count,
  rag_sources)

Both new tables are tenant-consistent through a composite foreign key to
repositories(id, organization_id). Requires the pgvector extension created
by c3d4e5f6a7b8.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'repository_indexes',
        sa.Column('organization_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('index_status', sa.String(length=50), server_default='pending', nullable=False),
        sa.Column('requested_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('index_commit_sha', sa.String(length=64), nullable=True),
        sa.Column('embedding_model', sa.String(length=200), nullable=True),
        sa.Column('embedding_dimensions', sa.Integer(), nullable=True),
        sa.Column('file_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('chunk_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('claimed_by', sa.String(length=255), nullable=True),
        sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.String(length=255), nullable=True),
        sa.Column('last_indexed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "index_status IN ('pending','queued','indexing','ready','failed')",
            name='ck_repository_index_status',
        ),
        sa.CheckConstraint('attempt_count >= 0', name='ck_repository_index_attempt_count'),
        sa.CheckConstraint('file_count >= 0', name='ck_repository_index_file_count'),
        sa.CheckConstraint('chunk_count >= 0', name='ck_repository_index_chunk_count'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['repository_id', 'organization_id'],
            ['repositories.id', 'repositories.organization_id'],
            name='fk_repository_index_repo_tenant_consistent',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('repository_id', name='uq_repository_index_repository'),
        sa.UniqueConstraint('id', 'organization_id', name='uq_repository_index_id_org'),
    )
    op.create_index(
        'ix_repository_indexes_org_status', 'repository_indexes',
        ['organization_id', 'index_status'], unique=False,
    )
    op.create_index(
        'ix_repository_indexes_claim', 'repository_indexes',
        ['index_status', 'next_retry_at'], unique=False,
    )

    op.create_table(
        'code_chunks',
        sa.Column('organization_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('file_path', sa.String(length=1024), nullable=False),
        sa.Column('language', sa.String(length=50), nullable=True),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('start_line', sa.BigInteger(), nullable=False),
        sa.Column('end_line', sa.BigInteger(), nullable=False),
        sa.Column('symbol', sa.String(length=255), nullable=True),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.Column('char_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('blob_sha', sa.String(length=64), nullable=True),
        sa.Column('commit_sha', sa.String(length=64), nullable=True),
        sa.Column('embedding', Vector(1536), nullable=False),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('chunk_index >= 0', name='ck_code_chunk_index'),
        sa.CheckConstraint('start_line >= 1', name='ck_code_chunk_start_line'),
        sa.CheckConstraint('end_line >= start_line', name='ck_code_chunk_line_range'),
        sa.CheckConstraint('char_count >= 0', name='ck_code_chunk_char_count'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['repository_id', 'organization_id'],
            ['repositories.id', 'repositories.organization_id'],
            name='fk_code_chunk_repo_tenant_consistent',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('repository_id', 'file_path', 'chunk_index', name='uq_code_chunk_file_index'),
    )
    op.create_index('ix_code_chunks_org_repo', 'code_chunks', ['organization_id', 'repository_id'], unique=False)
    op.create_index('ix_code_chunks_repo_file', 'code_chunks', ['repository_id', 'file_path'], unique=False)

    op.add_column(
        'pull_request_reviews',
        sa.Column('rag_enabled', sa.Boolean(), server_default='false', nullable=False),
    )
    op.add_column(
        'pull_request_reviews',
        sa.Column('rag_chunk_count', sa.Integer(), server_default='0', nullable=False),
    )
    op.add_column(
        'pull_request_reviews',
        sa.Column('rag_sources', JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('pull_request_reviews', 'rag_sources')
    op.drop_column('pull_request_reviews', 'rag_chunk_count')
    op.drop_column('pull_request_reviews', 'rag_enabled')
    op.drop_index('ix_code_chunks_repo_file', table_name='code_chunks')
    op.drop_index('ix_code_chunks_org_repo', table_name='code_chunks')
    op.drop_table('code_chunks')
    op.drop_index('ix_repository_indexes_claim', table_name='repository_indexes')
    op.drop_index('ix_repository_indexes_org_status', table_name='repository_indexes')
    op.drop_table('repository_indexes')
