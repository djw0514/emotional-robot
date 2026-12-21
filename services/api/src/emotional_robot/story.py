"""Opt-in, user-curated fictional continuity. Never a real-world memory source."""

import time

from sqlalchemy import delete, func, or_, select, update

from .characters import bump_context_epoch
from .models import (
    ChatRun,
    Conversation,
    ConversationSummary,
    DeletionReceipt,
    Message,
    StoryNote,
    StorySettings,
    StoryTurn,
)

NOTE_LIMIT = 30


def scope(model, uid, cid):
    return model.user_id == uid, model.character_id == cid


def relationship(session, uid, cid):
    count = session.scalar(
        select(func.count()).select_from(StoryTurn).where(*scope(StoryTurn, uid, cid))
    )
    stage = "初识" if count < 5 else "熟悉" if count < 20 else "默契"
    return {"turn_count": count, "stage": stage}


def story_notes(session, uid, cid):
    return list(
        session.scalars(
            select(StoryNote)
            .where(*scope(StoryNote, uid, cid))
            .order_by(StoryNote.updated_at.desc(), StoryNote.id.desc())
            .limit(NOTE_LIMIT)
        )
    )


def expired(note, now):
    return note.expired or (note.expires_at is not None and note.expires_at <= now)


def _exclude_echoes(session, uid, cid, sources):
    """Transcripts stay visible. Remove the old facts as future prompt inputs.

    Assistant echoes can be transitive. Conservatively exclude historical
    replies for this character's roleplay sessions, without touching other
    characters, companion sessions, or the greeting supplied by the card.
    """
    chats = select(Conversation.id).where(
        *scope(Conversation, uid, cid), Conversation.mode == "roleplay"
    )
    session.execute(
        update(Message)
        .where(
            Message.user_id == uid,
            Message.conversation_id.in_(chats),
            or_(
                Message.id.in_(sources),
                (Message.role == "assistant") & (Message.origin != "character_greeting"),
            ),
        )
        .values(context_allowed=False)
    )
    session.execute(
        update(ConversationSummary)
        .where(ConversationSummary.user_id == uid, ConversationSummary.conversation_id.in_(chats))
        .values(status="invalidated", content="", source_message_ids=[])
    )
    # Message history remains available through the normal, authenticated UI.
    # Don't keep a second replayable copy of an old generation.
    session.execute(
        update(ChatRun)
        .where(
            ChatRun.user_id == uid,
            ChatRun.conversation_id.in_(chats),
            ChatRun.status == "completed",
        )
        .values(content="", prompt_manifest={})
    )


def story_context(session, uid, cid):
    """Called only for roleplay, under the same user lock as prompt assembly."""
    settings = session.get(StorySettings, (uid, cid))
    if not settings:
        return None
    notes = story_notes(session, uid, cid)
    now = time.time()
    stale = [note for note in notes if not note.expired and expired(note, now)]
    if stale:
        for note in stale:
            note.expired = True
        _exclude_echoes(session, uid, cid, [n.source_message_id for n in stale])
        bump_context_epoch(session, uid)
    if not settings.enabled:
        return None
    return {
        **relationship(session, uid, cid),
        "notes": [
            {
                "id": n.id,
                "revision": n.revision,
                "content": n.content,
                "source_message_id": n.source_message_id,
                "expires_at": n.expires_at,
            }
            for n in notes
            if not expired(n, now)
        ],
    }


def record_turn(session, run, character_id, reply):
    # The chat run and its source IDs are also the idempotency boundary.
    settings = session.get(StorySettings, (run.user_id, character_id))
    if settings and settings.enabled:
        session.flush()
        session.add(
            StoryTurn(
                run_id=run.id,
                user_id=run.user_id,
                character_id=character_id,
                source_message_id=run.user_message_id,
                reply_id=reply.id,
            )
        )
        settings.revision += 1


def remove_story_sources(session, uid, sources):
    """Normal message deletion and journal replay both call this function."""
    if not sources:
        return
    impacted = set(
        session.scalars(
            select(StoryNote.character_id).where(
                StoryNote.user_id == uid, StoryNote.source_message_id.in_(sources)
            )
        )
    )
    turns = (
        StoryTurn.user_id == uid,
        or_(StoryTurn.source_message_id.in_(sources), StoryTurn.reply_id.in_(sources)),
    )
    impacted.update(session.scalars(select(StoryTurn.character_id).where(*turns)))
    if impacted:
        session.execute(
            delete(StoryNote).where(
                StoryNote.user_id == uid, StoryNote.source_message_id.in_(sources)
            )
        )
        session.execute(delete(StoryTurn).where(*turns))
        session.execute(
            update(StorySettings)
            .where(StorySettings.user_id == uid, StorySettings.character_id.in_(impacted))
            .values(revision=StorySettings.revision + 1)
        )


def apply_story_event(session, event, *, editing=False):
    """Revoke an old note, clear progress, or pause, including on a restored DB.

    The journal contains identifiers only. When restoring a backup predating
    a correction, discard its stale note instead of recreating private text.
    """
    uid, cid, action = event["user_id"], event["character_id"], event["action"]
    if session.get(DeletionReceipt, event["id"]):
        return False
    settings = session.get(StorySettings, (uid, cid))
    scoped = scope(StoryNote, uid, cid)
    sources = set(event["source_message_ids"])
    if action == "all":
        sources.update(session.scalars(select(StoryNote.source_message_id).where(*scoped)))
        session.execute(delete(StoryNote).where(*scoped))
    if action == "note" and not editing:
        session.execute(delete(StoryNote).where(*scoped, StoryNote.id == event["note_id"]))
    if action in {"all", "relationship"}:
        session.execute(delete(StoryTurn).where(*scope(StoryTurn, uid, cid)))
    if action == "pause" and settings:
        settings.enabled = False
    if action in {"note", "all", "pause"}:
        _exclude_echoes(session, uid, cid, sources)
    if settings:
        settings.revision += 1
    bump_context_epoch(session, uid)
    session.add(DeletionReceipt(id=event["id"], user_id=uid))
    return True
