"""Keep credential mutation versions even after a user deletes their model key."""

import sqlalchemy as sa
from alembic import op

revision = "0004_model_key_versions"
down_revision = "0003_user_model_keys"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_model_key_versions",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("user_model_key_versions")
