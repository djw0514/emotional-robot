"""Safe source cards for answers grounded in a web search."""

import sqlalchemy as sa
from alembic import op

revision = "0009_web_references"
down_revision = "0008_story"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "web_references",
        sa.Column(
            "message_id",
            sa.String(36),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("chat_runs.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("sources", sa.JSON(), nullable=False),
    )
    op.create_index("ix_web_references_user_id", "web_references", ["user_id"])


def downgrade():
    op.drop_table("web_references")
