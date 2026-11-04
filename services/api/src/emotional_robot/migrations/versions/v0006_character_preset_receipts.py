"""Track starter-card installation independently from editable card lifetime."""

import time

import sqlalchemy as sa
from alembic import op

revision = "0006_character_preset_receipts"
down_revision = "0005_characters_context"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "character_preset_receipts",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("preset_key", sa.String(80), primary_key=True),
        sa.Column("installed_at", sa.Float(), nullable=False),
    )
    receipts = sa.table(
        "character_preset_receipts",
        sa.column("user_id", sa.String(36)),
        sa.column("preset_key", sa.String(80)),
        sa.column("installed_at", sa.Float()),
    )
    characters = sa.table(
        "characters",
        sa.column("user_id", sa.String(36)),
        sa.column("preset_key", sa.String(80)),
        sa.column("created_at", sa.Float()),
    )
    versions = sa.table(
        "context_versions",
        sa.column("user_id", sa.String(36)),
        sa.column("characters_initialized", sa.Boolean()),
    )
    bind = op.get_bind()
    bind.execute(
        receipts.insert().from_select(
            ["user_id", "preset_key", "installed_at"],
            sa.select(
                characters.c.user_id, characters.c.preset_key, sa.func.min(characters.c.created_at)
            )
            .where(characters.c.preset_key.in_(("reigen", "isla")))
            .group_by(characters.c.user_id, characters.c.preset_key),
        )
    )
    # v5 installed Reigen exactly once. Even if it was deleted, do not seed it again.
    bind.execute(
        receipts.insert().from_select(
            ["user_id", "preset_key", "installed_at"],
            sa.select(versions.c.user_id, sa.literal("reigen"), sa.literal(time.time())).where(
                versions.c.characters_initialized.is_(True),
                ~sa.exists().where(
                    receipts.c.user_id == versions.c.user_id,
                    receipts.c.preset_key == "reigen",
                ),
            ),
        )
    )


def downgrade():
    op.drop_table("character_preset_receipts")
