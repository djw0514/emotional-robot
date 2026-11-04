"""Source-backed rolling excerpts; no model calls and no inferred long-term facts."""

from sqlalchemy import select

from .models import ConversationSummary, Message


def prepare_summary(
    messages,
    *,
    user_id,
    character_id,
    conversation_id,
    context_epoch,
    keep_recent=20,
    trigger_messages=40,
    max_chars=1600,
):
    """Keep whole source messages in a bounded chronological excerpt.

    This is deliberately labelled extractive, not an LLM semantic summary. It
    preserves negation/qualifiers instead of shortening a source mid-sentence.
    """
    eligible = [
        message
        for message in messages
        if message.get("user_id", user_id) == user_id
        and message.get("conversation_id", conversation_id) == conversation_id
        and message.get("role") in ("user", "assistant")
        and message.get("context_allowed", True)
        and not message.get("deleted", False)
        and message.get("content")
        and message.get("id")
    ]
    if keep_recent < 1 or trigger_messages <= keep_recent or max_chars < 100:
        raise ValueError("invalid_summary_configuration")
    if len(eligible) < trigger_messages:
        return None
    older = eligible[:-keep_recent]
    chosen, length = [], 0
    for message in reversed(older):
        line = ("用户" if message["role"] == "user" else "助手") + "：" + message["content"]
        if length + len(line) + 1 <= max_chars:
            chosen.append((message, line))
            length += len(line) + 1
    if not chosen:
        return None
    chosen.reverse()
    return {
        "user_id": user_id,
        "character_id": character_id,
        "conversation_id": conversation_id,
        "content": "历史摘录（保留原话，不作为新事实）：\n" + "\n".join(line for _, line in chosen),
        "source_message_ids": [message["id"] for message, _ in chosen],
        "source_epoch": context_epoch,
        "status": "active",
        "method": "extractive",
    }


def summary_is_valid(summary, messages, *, user_id, conversation_id, context_epoch):
    if (
        summary.get("user_id", user_id) != user_id
        or summary.get("conversation_id", conversation_id) != conversation_id
    ):
        return False
    if summary.get("status") != "active" or summary.get("source_epoch") != context_epoch:
        return False
    available = {
        message["id"]
        for message in messages
        if message.get("id")
        and message.get("user_id", user_id) == user_id
        and message.get("conversation_id", conversation_id) == conversation_id
        and message.get("content")
        and message.get("context_allowed", True)
        and not message.get("deleted", False)
    }
    ids = summary.get("source_message_ids", [])
    return bool(ids) and len(ids) == len(set(ids)) and set(ids) <= available


def as_summary(row):
    return {
        key: getattr(row, key)
        for key in (
            "id",
            "user_id",
            "character_id",
            "conversation_id",
            "content",
            "source_message_ids",
            "source_epoch",
            "status",
            "revision",
            "created_at",
        )
    }


def refresh_summary(
    session,
    user_id,
    conversation,
    context_epoch,
    *,
    keep_recent=20,
    trigger_messages=40,
    max_chars=1600,
):
    """Refresh under the caller's user lock and consistent context snapshot."""
    rows = list(
        session.scalars(
            select(Message)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == conversation.id,
                Message.context_allowed.is_(True),
                Message.deleted.is_(False),
            )
            .order_by(Message.created_at, Message.id)
        )
    )
    messages = [
        {
            key: getattr(row, key)
            for key in (
                "id",
                "user_id",
                "conversation_id",
                "role",
                "content",
                "context_allowed",
                "deleted",
            )
        }
        for row in rows
    ]
    existing = list(
        session.scalars(
            select(ConversationSummary)
            .where(
                ConversationSummary.user_id == user_id,
                ConversationSummary.conversation_id == conversation.id,
                ConversationSummary.status == "active",
            )
            .order_by(ConversationSummary.created_at.desc())
        )
    )
    for row in existing:
        if not summary_is_valid(
            as_summary(row),
            messages,
            user_id=user_id,
            conversation_id=conversation.id,
            context_epoch=context_epoch,
        ):
            row.status, row.content, row.source_message_ids = "invalidated", "", []
    prepared = prepare_summary(
        messages,
        user_id=user_id,
        character_id=conversation.character_id,
        conversation_id=conversation.id,
        context_epoch=context_epoch,
        keep_recent=keep_recent,
        trigger_messages=trigger_messages,
        max_chars=max_chars,
    )
    if prepared is None:
        return next((row for row in existing if row.status == "active"), None)
    source_ids = prepared["source_message_ids"]
    for row in existing:
        if (
            row.status == "active"
            and row.source_epoch == context_epoch
            and row.source_message_ids == source_ids
        ):
            return row
    for row in existing:
        if row.status == "active":
            row.status = "superseded"
    row = ConversationSummary(**{key: value for key, value in prepared.items() if key != "method"})
    session.add(row)
    session.flush()
    return row
