"""Login: email + password on learners, roles, and server-side sessions.

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("learners", sa.Column("email", sa.String(255), nullable=True))
    op.add_column("learners", sa.Column("password_hash", sa.String(255), nullable=True))
    op.add_column("learners", sa.Column("role", sa.String(10), nullable=False, server_default="learner"))
    op.create_unique_constraint("learners_email_key", "learners", ["email"])
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("learner_id", sa.Integer, sa.ForeignKey("learners.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table("auth_sessions")
    op.drop_constraint("learners_email_key", "learners")
    for c in ("role", "password_hash", "email"):
        op.drop_column("learners", c)
