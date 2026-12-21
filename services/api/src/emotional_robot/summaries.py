"""Source-backed rolling excerpts; no model calls and no inferred long-term facts."""

from sqlalchemy import select

from .models import ConversationSummary, Message

SUMMARY_WINDOW = 200


def _usable(message, user_id, conversation_id):
    return (
        message.get("user_id", user_id) == user_id
        and message.get("conversation_id", conversation_id) == conversation_id
        and message.get("role") in ("user", "assistant")
        and message.get("context_allowed", True)
        and not message.get("deleted", False)
        and message.get("content")
        and message.get("id")
    )


def _turn(question, answer):
    return {
        "text": f"用户：{question['content']}\n助手：{answer['content']}",
        "ids": [question["id"], answer["id"]],
    }


def _excerpt(turns):
    return "历史摘录（保留原话，不作为新事实）：\n" + "\n".join(turn["text"] for turn in turns)


def _pairs(messages, capacity):
    for index in range(len(messages) - 1, 0, -1):
        question, answer = messages[index - 1], messages[index]
        if question["role"] != "user" or answer["role"] != "assistant":
            continue
        # Never allocate a combined string for a pair too large even by itself.
        if len(question["content"]) + len(answer["content"]) + len("用户：\n助手：") <= capacity:
            yield _turn(question, answer)


def _rolling_pairs(older, capacity, previous):
    """Stream newest pairs first, reusing the previous verified window."""
    if previous:
        ids = previous["source_message_ids"]
        # The last saved answer is the watermark. A split question becomes
        # eligible only when its answer also leaves the live history window.
        end = next((i + 1 for i in reversed(range(len(older))) if older[i]["id"] == ids[-1]), 0)
        start = end - len(ids)
        if start >= 0 and [m["id"] for m in older[start:end]] == ids:
            yield from _pairs(older[end:], capacity)
            yield from reversed(previous["turns"])
            # Only reached when every cached turn still fits. A larger cap
            # can unlock earlier turns, so permit a bounded lookback.
            older = older[:start]
    # A missing watermark, a source gap, or an invalidated excerpt falls
    # through to a bounded rebuild using the same selection policy.
    yield from _pairs(older, capacity)


def fit_summary(summary, fits):
    """Select whole turns against the caller's final serialized budget."""
    content = summary.get("content", "")
    ids = summary.get("source_message_ids", [])
    if fits(content):
        return content, ids
    chosen = []
    for turn in reversed(summary.get("turns", [])):
        if fits(_excerpt([turn, *chosen])):
            chosen.insert(0, turn)
    if not chosen:
        # Without verified turn boundaries only the entire excerpt is safe.
        return None, []
    return _excerpt(chosen), [mid for turn in chosen for mid in turn["ids"]]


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
    _previous=None,
):
    """Keep whole source messages in a bounded chronological excerpt.

    This is deliberately labelled extractive, not an LLM semantic summary. It
    preserves negation/qualifiers instead of shortening a source mid-sentence.
    """
    eligible = [m for m in messages if _usable(m, user_id, conversation_id)]
    if keep_recent < 1 or trigger_messages <= keep_recent or max_chars < 100:
        raise ValueError("invalid_summary_configuration")
    if len(eligible) < trigger_messages:
        return None
    older = eligible[:-keep_recent]
    capacity = max_chars - len(_excerpt([]))
    chosen, remaining = [], capacity
    for turn in _rolling_pairs(older, capacity, _previous):
        if len(turn["text"]) > capacity:
            # A cached turn may exceed a newly reduced cap.
            continue
        size = len(turn["text"]) + int(bool(chosen))
        # A contiguous suffix of eligible pairs makes rolling updates and
        # cold rebuilds equivalent, including when a new turn evicts an old one.
        if size > remaining:
            break
        chosen.append(turn)
        remaining -= size
    if not chosen:
        return None
    chosen.reverse()
    return {
        "user_id": user_id,
        "character_id": character_id,
        "conversation_id": conversation_id,
        "content": _excerpt(chosen),
        "turns": chosen,
        "source_message_ids": [mid for turn in chosen for mid in turn["ids"]],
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
    available = {m["id"] for m in messages if _usable(m, user_id, conversation_id)}
    ids = summary.get("source_message_ids", [])
    return bool(ids) and len(ids) == len(set(ids)) and set(ids) <= available


def as_summary(row, *, recent=None):
    result = {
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
    if recent is None or row.status != "active":
        return result
    # Never recover turn boundaries by parsing potentially multiline user
    # text. Reconstruct from the same transaction snapshot used for refresh.
    by_id = {m["id"]: m for m in recent if _usable(m, row.user_id, row.conversation_id)}
    ids = row.source_message_ids
    turns = []
    for index in range(0, len(ids) - 1, 2):
        question, answer = by_id.get(ids[index]), by_id.get(ids[index + 1])
        if question and answer and question["role"] == "user" and answer["role"] == "assistant":
            turns.append(_turn(question, answer))
    if (
        not turns
        or len(turns) * 2 != len(ids)
        or len(ids) != len(set(ids))
        or _excerpt(turns) != row.content
    ):
        result.update(status="invalidated", content="", source_message_ids=[])
    else:
        result["turns"] = turns
    return result


def refresh_summary(
    session,
    user_id,
    conversation,
    context_epoch,
    *,
    recent=None,
    keep_recent=20,
    trigger_messages=40,
    max_chars=1600,
):
    """Reuse the caller's ordered, scoped history snapshot under its user lock."""
    limit = max(SUMMARY_WINDOW, trigger_messages)
    if recent is None:
        rows = session.execute(
            select(Message.id, Message.role, Message.content)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == conversation.id,
                Message.context_allowed.is_(True),
                Message.deleted.is_(False),
                Message.content != "",
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        recent = rows.mappings().all()[::-1]
    messages = recent[-limit:]
    existing = list(
        session.scalars(
            select(ConversationSummary)
            .where(
                ConversationSummary.user_id == user_id,
                ConversationSummary.conversation_id == conversation.id,
                ConversationSummary.status == "active",
            )
            .order_by(ConversationSummary.created_at.desc(), ConversationSummary.id.desc())
        )
    )
    previous = None
    for row in existing:
        snapshot = as_summary(row, recent=messages)
        if (
            row.character_id != conversation.character_id
            or snapshot["status"] != "active"
            or row.source_epoch != context_epoch
        ):
            row.status, row.content, row.source_message_ids = "invalidated", "", []
        elif previous is None:
            previous = snapshot
    prepared = prepare_summary(
        messages,
        user_id=user_id,
        character_id=conversation.character_id,
        conversation_id=conversation.id,
        context_epoch=context_epoch,
        keep_recent=keep_recent,
        trigger_messages=trigger_messages,
        max_chars=max_chars,
        _previous=previous,
    )
    for row in existing:
        if row.status != "active":
            continue
        if prepared and row.source_message_ids == prepared["source_message_ids"]:
            if row.content == prepared["content"]:
                return row
            row.status, row.content, row.source_message_ids = "invalidated", "", []
        else:
            row.status = "superseded"
    if prepared is None:
        return None
    row = ConversationSummary(
        **{key: value for key, value in prepared.items() if key not in ("method", "turns")}
    )
    session.add(row)
    session.flush()
    return row
