"""Bound work for chat history, summary lookup, stream admission and task polling."""

from alembic import op

revision = "0007_chat_task_indexes"
down_revision = "0006_character_preset_receipts"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_messages_history", "messages", ["conversation_id", "created_at", "id"]),
    (
        "ix_summary_active",
        "conversation_summaries",
        ["conversation_id", "status", "created_at", "id"],
    ),
    ("ix_runs_admission", "chat_runs", ["conversation_id", "status", "created_at"]),
    ("ix_task_available", "memory_tasks", ["status", "available_at"]),
    ("ix_task_lease", "memory_tasks", ["status", "lease_until"]),
)


def upgrade():
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade():
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
