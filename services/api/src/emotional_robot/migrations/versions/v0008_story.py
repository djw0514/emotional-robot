"""Opt-in roleplay notes, successful interaction sources and history pagination."""

import sqlalchemy as sa
from alembic import op

revision = "0008_story"
down_revision = "0007_chat_task_indexes"
branch_labels = None
depends_on = None


def scope():
    return (
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "character_id",
            sa.String(36),
            sa.ForeignKey("characters.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )


def upgrade():
    # Older roleplay retries can otherwise leave a second, untracked copy
    # of the same failed input in history after a saved note is revoked.
    # "invalidated" is ambiguous on old servers (also used for completed
    # chats after unrelated message deletion). Keep those rows unchanged.
    op.execute(
        """UPDATE messages SET context_allowed = FALSE
           WHERE role = 'user' AND id IN (
             SELECT r.user_message_id FROM chat_runs r
             JOIN conversations c ON c.id = r.conversation_id
             WHERE c.mode = 'roleplay'
               AND r.status IN ('failed', 'cancelled', 'interrupted', 'running', 'pending')
           )"""
    )
    op.create_index(
        "ix_conversations_history", "conversations", ["user_id", "character_id", "created_at", "id"]
    )
    op.create_table(
        "story_settings",
        *scope(),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "character_id"),
    )
    op.create_table(
        "story_notes",
        sa.Column("id", sa.String(36), primary_key=True),
        *scope(),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column(
            "source_message_id",
            sa.String(36),
            sa.ForeignKey("messages.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=True),
        sa.Column("expired", sa.Boolean(), nullable=False),
    )
    op.create_index(
        "ix_story_notes_scope", "story_notes", ["user_id", "character_id", "updated_at"]
    )
    op.create_table(
        "story_turns",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("chat_runs.id"), primary_key=True),
        *scope(),
        sa.Column(
            "source_message_id",
            sa.String(36),
            sa.ForeignKey("messages.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "reply_id", sa.String(36), sa.ForeignKey("messages.id"), nullable=False, unique=True
        ),
    )
    op.create_index("ix_story_turns_scope", "story_turns", ["user_id", "character_id"])


def downgrade():
    op.drop_table("story_turns")
    op.drop_table("story_notes")
    op.drop_table("story_settings")
    op.drop_index("ix_conversations_history", table_name="conversations")
