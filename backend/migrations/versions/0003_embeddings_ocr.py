"""Passage embeddings (pgvector) for related passages; OCR page count on courses.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("passages", sa.Column("embedding", Vector(384), nullable=True))
    op.execute("CREATE INDEX passages_embedding_hnsw ON passages USING hnsw (embedding vector_cosine_ops)")
    op.add_column("courses", sa.Column("ocr_pages", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("courses", "ocr_pages")
    op.execute("DROP INDEX IF EXISTS passages_embedding_hnsw")
    op.drop_column("passages", "embedding")
