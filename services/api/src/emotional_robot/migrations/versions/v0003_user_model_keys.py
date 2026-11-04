"""Store each user's model credential encrypted with a separately held server key."""

import sqlalchemy as sa
from alembic import op

revision = "0003_user_model_keys"
down_revision = "0002_vectors_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_model_credentials",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("encrypted_key", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )


def downgrade():
    op.drop_table("user_model_credentials")
