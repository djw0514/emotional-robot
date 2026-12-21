import time
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def identifier() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    memory_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    memory_epoch: Mapped[int] = mapped_column(Integer, default=0)


class UserModelCredential(Base):
    __tablename__ = "user_model_credentials"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    encrypted_key: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class UserModelKeyVersion(Base):
    __tablename__ = "user_model_key_versions"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=0)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_history", "user_id", "character_id", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    character_id: Mapped[str] = mapped_column(String(80), default="companion")
    title: Mapped[str] = mapped_column(String(100), default="新对话")
    mode: Mapped[str] = mapped_column(String(20), default="companion")
    scene: Mapped[str] = mapped_column(Text, default="")
    scene_revision: Mapped[int] = mapped_column(Integer, default=1)
    greeting_initialized: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "client_id"),
        Index("ix_messages_history", "conversation_id", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    role: Mapped[str] = mapped_column(String(12))
    origin: Mapped[str] = mapped_column(String(40), default="conversation")
    content: Mapped[str] = mapped_column(Text)
    memory_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    context_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Memory(Base):
    __tablename__ = "memories"
    __table_args__ = (Index("ix_memory_scope", "user_id", "character_id", "status"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    character_id: Mapped[str] = mapped_column(String(80), default="companion")
    kind: Mapped[str] = mapped_column(String(20), default="fact")
    predicate: Mapped[str] = mapped_column(String(80), default="note")
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    source_type: Mapped[str] = mapped_column(String(30), default="manual")
    source_message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"), nullable=True)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class MemoryVersion(Base):
    __tablename__ = "memory_versions"
    __table_args__ = (UniqueConstraint("memory_id", "revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    memory_id: Mapped[str] = mapped_column(ForeignKey("memories.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class MemoryEvidence(Base):
    __tablename__ = "memory_evidence"
    __table_args__ = (UniqueConstraint("memory_id", "message_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    memory_id: Mapped[str] = mapped_column(ForeignKey("memories.id"), index=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)


class Task(Base):
    __tablename__ = "memory_tasks"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "dedupe_key"),
        Index("ix_task_available", "status", "available_at"),
        Index("ix_task_lease", "status", "lease_until"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    dedupe_key: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[float] = mapped_column(Float, default=0)
    available_at: Mapped[float] = mapped_column(Float, default=0)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class ChatRun(Base):
    __tablename__ = "chat_runs"
    __table_args__ = (
        UniqueConstraint("conversation_id", "client_id"),
        Index("ix_runs_admission", "conversation_id", "status", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    client_id: Mapped[str] = mapped_column(String(100))
    user_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    memory_epoch: Mapped[int] = mapped_column(Integer)
    context_epoch: Mapped[int] = mapped_column(Integer, default=0)
    prompt_manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    content: Mapped[str] = mapped_column(Text, default="")
    memory_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class WebReference(Base):
    """Public display metadata only. Search excerpts never enter this table."""

    __tablename__ = "web_references"
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("chat_runs.id", ondelete="CASCADE"), unique=True)
    sources: Mapped[list] = mapped_column(JSON)


class MemoryEmbedding(Base):
    __tablename__ = "memory_embeddings"
    __table_args__ = (UniqueConstraint("memory_id", "model_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    memory_id: Mapped[str] = mapped_column(ForeignKey("memories.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    model_id: Mapped[str] = mapped_column(String(64), index=True)
    dimensions: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list] = mapped_column(Vector().with_variant(JSON, "sqlite"))


class DeletionReceipt(Base):
    __tablename__ = "deletion_receipts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    applied_at: Mapped[float] = mapped_column(Float, default=time.time)


class ContextVersion(Base):
    __tablename__ = "context_versions"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer, default=0)
    characters_initialized: Mapped[bool] = mapped_column(Boolean, default=False)


class CharacterPresetReceipt(Base):
    __tablename__ = "character_preset_receipts"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    preset_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    installed_at: Mapped[float] = mapped_column(Float, default=time.time)


class Character(Base):
    __tablename__ = "characters"
    __table_args__ = (UniqueConstraint("user_id", "legacy_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    legacy_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    preset_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    personality: Mapped[str] = mapped_column(Text, default="")
    scenario: Mapped[str] = mapped_column(Text, default="")
    first_mes: Mapped[str] = mapped_column(Text, default="")
    mes_example: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(20), default="companion")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class CharacterVersion(Base):
    __tablename__ = "character_versions"
    __table_args__ = (UniqueConstraint("character_id", "revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    fields: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Worldbook(Base):
    __tablename__ = "worldbooks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    scan_depth: Mapped[int] = mapped_column(Integer, default=8)
    token_budget: Mapped[int] = mapped_column(Integer, default=1200)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class WorldbookEntry(Base):
    __tablename__ = "worldbook_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    book_id: Mapped[str] = mapped_column(ForeignKey("worldbooks.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    content: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    constant: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class CharacterWorldbook(Base):
    __tablename__ = "character_worldbooks"
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id"), primary_key=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("worldbooks.id"), primary_key=True)


class Persona(Base):
    __tablename__ = "personas"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    name_explicit: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class ConversationSummary(Base):
    __tablename__ = "conversation_summaries"
    __table_args__ = (Index("ix_summary_active", "conversation_id", "status", "created_at", "id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    character_id: Mapped[str] = mapped_column(String(80))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    content: Mapped[str] = mapped_column(Text)
    source_message_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_epoch: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class StorySettings(Base):
    __tablename__ = "story_settings"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    character_id: Mapped[str] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=0)


class StoryNote(Base):
    __tablename__ = "story_notes"
    __table_args__ = (Index("ix_story_notes_scope", "user_id", "character_id", "updated_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"))
    source_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), unique=True)
    content: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    expired: Mapped[bool] = mapped_column(Boolean, default=False)


class StoryTurn(Base):
    __tablename__ = "story_turns"
    __table_args__ = (Index("ix_story_turns_scope", "user_id", "character_id"),)
    run_id: Mapped[str] = mapped_column(ForeignKey("chat_runs.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"))
    source_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), unique=True)
    reply_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), unique=True)


class CharacterState(Base):
    __tablename__ = "character_states"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id"), primary_key=True)
    values: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)
