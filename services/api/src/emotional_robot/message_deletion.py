"""User-requested message deletion with durable source and replay fences."""

import time
import uuid

from sqlalchemy import delete, or_, select, update

from .models import (
    ChatRun,
    Conversation,
    ConversationSummary,
    DeletionReceipt,
    Memory,
    MemoryEmbedding,
    MemoryEvidence,
    MemoryVersion,
    Message,
    Task,
    User,
    WebReference,
)


def source_closure(session, user_id, source_ids, memory_ids=()):
    sources, memories = set(source_ids), set(memory_ids)
    while True:
        before = len(sources), len(memories)
        memories.update(
            session.scalars(
                select(Memory.id).where(
                    Memory.user_id == user_id,
                    or_(
                        Memory.source_message_id.in_(sources),
                        Memory.id.in_(
                            select(MemoryEvidence.memory_id).where(
                                MemoryEvidence.message_id.in_(sources)
                            )
                        ),
                    ),
                )
            )
        )
        sources.update(
            session.scalars(
                select(Memory.source_message_id).where(
                    Memory.id.in_(memories),
                    Memory.user_id == user_id,
                    Memory.source_message_id.is_not(None),
                )
            )
        )
        sources.update(
            session.scalars(
                select(MemoryEvidence.message_id)
                .join(Memory, Memory.id == MemoryEvidence.memory_id)
                .where(Memory.id.in_(memories), Memory.user_id == user_id)
            )
        )
        if before == (len(sources), len(memories)):
            return sources, memories


def apply_message_event(session, event, *, fresh=True):
    """Also used when replaying a snapshot. Tombstones keep source IDs stable."""
    from .characters import bump_context_epoch
    from .story import remove_story_sources

    uid = event["user_id"]
    conv_ids = event.get("conversation_ids", [])
    targets = set(event.get("message_ids", [])) | set(event.get("source_message_ids", []))
    if conv_ids:
        targets.update(
            session.scalars(
                select(Message.id).where(
                    Message.user_id == uid, Message.conversation_id.in_(conv_ids)
                )
            )
        )
    sources, ids = source_closure(session, uid, targets, event.get("memory_ids", []))
    remove_story_sources(session, uid, sources)
    session.execute(
        update(Message)
        .where(Message.user_id == uid, Message.id.in_(sources))
        .values(
            content="",
            deleted=True,
            memory_allowed=False,
            context_allowed=False,
        )
    )
    session.execute(
        update(Memory)
        .where(Memory.user_id == uid, Memory.id.in_(ids), Memory.status != "deleted")
        .values(status="deleted", revision=Memory.revision + 1, updated_at=time.time())
    )
    session.execute(
        update(Memory)
        .where(Memory.user_id == uid, Memory.id.in_(ids))
        .values(content="", source_message_id=None, pinned=False)
    )
    for model in (MemoryEmbedding, MemoryEvidence, MemoryVersion):
        session.execute(delete(model).where(model.memory_id.in_(ids)))
    if conv_ids:
        session.execute(
            update(Conversation)
            .where(
                Conversation.user_id == uid,
                Conversation.id.in_(conv_ids),
                Conversation.deleted.is_(False),
            )
            .values(
                deleted=True, title="", scene="", scene_revision=Conversation.scene_revision + 1
            )
        )
    if fresh:
        session.execute(delete(WebReference).where(WebReference.user_id == uid))
        # Existing replies may echo the source in a different conversation.
        session.execute(
            update(ChatRun)
            .where(ChatRun.user_id == uid)
            .values(
                content="",
                memory_ids=[],
                status="invalidated",
                prompt_manifest={},
            )
        )
        session.execute(
            update(Message)
            .where(Message.user_id == uid, Message.role == "assistant")
            .values(content="", context_allowed=False)
        )
        session.execute(
            update(ConversationSummary)
            .where(ConversationSummary.user_id == uid)
            .values(
                content="",
                status="invalidated",
                source_message_ids=[],
            )
        )
        session.execute(
            update(User).where(User.id == uid).values(memory_epoch=User.memory_epoch + 1)
        )
        bump_context_epoch(session, uid)
        session.add(DeletionReceipt(id=event["id"], user_id=uid))
    return len(sources), len(ids)


def request_message_deletion(session, user_id, message_ids, conversation_ids, ledger):
    targets = set(message_ids)
    if conversation_ids:
        targets.update(
            session.scalars(
                select(Message.id).where(
                    Message.user_id == user_id, Message.conversation_id.in_(conversation_ids)
                )
            )
        )
    sources, memories = source_closure(session, user_id, targets)
    event = {
        "user_id": user_id,
        "memory_ids": sorted(memories),
        "source_message_ids": sorted(sources),
        "message_ids": sorted(targets),
        "conversation_ids": list(conversation_ids),
        "kind": "messages",
    }
    event["id"] = ledger.record(
        user_id, memories, sources, message_ids=targets, conversation_ids=conversation_ids
    )
    count, memory_count = apply_message_event(session, event)
    task = Task(
        user_id=user_id,
        kind="delete",
        dedupe_key="messages:" + str(uuid.uuid4()),
        payload={"memory_ids": list(memories), "source_message_ids": list(sources)},
        status="completed",
    )
    session.add(task)
    session.flush()
    return {
        "id": task.id,
        "status": task.status,
        "affected_message_count": count,
        "affected_memory_count": memory_count,
        "affected_conversation_count": len(conversation_ids),
        "scope": "online_database",
        "assistant_echoes_cleared": True,
    }
