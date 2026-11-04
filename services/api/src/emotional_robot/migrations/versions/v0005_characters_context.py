"""Add user-owned characters, worldbooks and versioned prompt context."""

import sqlalchemy as sa
from alembic import op

revision = "0005_characters_context"
down_revision = "0004_model_key_versions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "conversations",
        sa.Column("mode", sa.String(20), nullable=False, server_default="companion"),
    )
    op.add_column("conversations", sa.Column("scene", sa.Text(), nullable=False, server_default=""))
    op.add_column(
        "conversations",
        sa.Column("scene_revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "conversations",
        sa.Column("greeting_initialized", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "conversations",
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "messages", sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "messages",
        sa.Column("origin", sa.String(40), nullable=False, server_default="conversation"),
    )
    op.add_column(
        "chat_runs", sa.Column("context_epoch", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "chat_runs", sa.Column("prompt_manifest", sa.JSON(), nullable=False, server_default="{}")
    )
    op.create_table(
        "context_versions",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("characters_initialized", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "characters",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("legacy_key", sa.String(80), nullable=True),
        sa.Column("preset_key", sa.String(80), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        *[
            sa.Column(name, sa.Text(), nullable=False)
            for name in ("description", "personality", "scenario", "first_mes", "mes_example")
        ],
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("user_id", "legacy_key"),
    )
    op.create_index("ix_characters_user_id", "characters", ["user_id"])
    op.create_table(
        "character_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("character_id", sa.String(36), sa.ForeignKey("characters.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("character_id", "revision"),
    )
    op.create_index("ix_character_versions_character_id", "character_versions", ["character_id"])
    op.create_table(
        "worldbooks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("scan_depth", sa.Integer(), nullable=False),
        sa.Column("token_budget", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_worldbooks_user_id", "worldbooks", ["user_id"])
    op.create_table(
        "worldbook_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("worldbooks.id"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("constant", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_worldbook_entries_book_id", "worldbook_entries", ["book_id"])
    op.create_table(
        "character_worldbooks",
        sa.Column("character_id", sa.String(36), sa.ForeignKey("characters.id"), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("worldbooks.id"), primary_key=True),
    )
    op.create_table(
        "personas",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("name_explicit", sa.Boolean(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "conversation_summaries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("character_id", sa.String(80), nullable=False),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_message_ids", sa.JSON(), nullable=False),
        sa.Column("source_epoch", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_conversation_summaries_user_id", "conversation_summaries", ["user_id"])
    op.create_index(
        "ix_conversation_summaries_conversation_id", "conversation_summaries", ["conversation_id"]
    )
    op.create_table(
        "character_states",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("character_id", sa.String(36), sa.ForeignKey("characters.id"), primary_key=True),
        sa.Column("values", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )


def downgrade():
    for table in (
        "character_states",
        "conversation_summaries",
        "personas",
        "character_worldbooks",
        "worldbook_entries",
        "worldbooks",
        "character_versions",
        "characters",
        "context_versions",
    ):
        op.drop_table(table)
    for table, fields in (
        ("chat_runs", ("prompt_manifest", "context_epoch")),
        ("messages", ("origin", "deleted")),
        ("conversations", ("deleted", "greeting_initialized", "scene_revision", "scene", "mode")),
    ):
        for field in fields:
            op.drop_column(table, field)
