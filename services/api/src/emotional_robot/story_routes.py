"""Management of explicitly saved, roleplay-only agreements."""

import time
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from .characters import bump_context_epoch, lock_user, resolve_character
from .models import ChatRun, Conversation, Message, StoryNote, StorySettings
from .schemas import Input
from .story import NOTE_LIMIT, apply_story_event, expired, relationship, scope, story_notes


class Change(Input):
    revision: int = Field(ge=0)


class Switch(Change):
    enabled: bool


class NoteEdit(Change):
    content: str = Field(min_length=1, max_length=300)
    ttl_days: int | None = Field(default=None, ge=0, le=365)


class NewNote(NoteEdit):
    source_message_id: str = Field(min_length=1, max_length=36)


class Reset(Change):
    target: Literal["relationship", "all"]


def _sources(uid, cid):
    return (
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(ChatRun, ChatRun.user_message_id == Message.id)
        .where(
            *scope(Conversation, uid, cid),
            Conversation.mode == "roleplay",
            Conversation.deleted.is_(False),
            Message.role == "user",
            Message.origin != "web_question",
            Message.user_id == uid,
            Message.deleted.is_(False),
            Message.context_allowed.is_(True),
            Message.content != "",
            ChatRun.user_id == uid,
            ChatRun.conversation_id == Conversation.id,
            ChatRun.status == "completed",
        )
    )


def _view(db, settings, conversation_id):
    uid, cid = settings.user_id, settings.character_id
    db.flush()
    now = time.time()
    notes = story_notes(db, uid, cid)
    sources = []
    if conversation_id and settings.enabled:
        sources = [
            {"id": msg.id, "content": msg.content}
            for msg in db.scalars(
                _sources(uid, cid)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(50)
            )
        ]
    return {
        "enabled": settings.enabled,
        "revision": settings.revision,
        **relationship(db, uid, cid),
        "notes": [
            {
                "id": note.id,
                "content": note.content,
                "revision": note.revision,
                "source_message_id": note.source_message_id,
                "conversation_id": note.conversation_id,
                "expires_at": note.expires_at,
                "expired": expired(note, now),
            }
            for note in notes
        ],
        "sources": sources,
    }


def _owned_note(db, settings, note_id):
    note = db.get(StoryNote, note_id)
    if not note or (note.user_id, note.character_id) != (settings.user_id, settings.character_id):
        raise HTTPException(404, "剧情约定不存在")
    return note


def _expiry(days):
    return time.time() + days * 86400 if days else None


def install_story_routes(app, factory, authenticate, ledger):
    router = APIRouter(prefix="/v1/characters/{character_id}/story")

    @contextmanager
    def managed(uid, character_id, conversation_id, revision=None, *, archived=False):
        with factory.begin() as db:
            if revision is not None:
                lock_user(db, uid)
            card = resolve_character(db, uid, character_id, allow_archived=archived)
            if conversation_id:
                chat = db.get(Conversation, conversation_id)
                if (
                    not chat
                    or chat.user_id != uid
                    or chat.character_id != card.id
                    or chat.deleted
                    or chat.mode != "roleplay"
                ):
                    raise HTTPException(404, "角色扮演会话不存在")
            settings = db.get(StorySettings, (uid, card.id))
            if settings is None:
                settings = StorySettings(
                    user_id=uid, character_id=card.id, enabled=False, revision=0
                )
                if revision is not None:
                    db.add(settings)
                    db.flush()
            if revision is not None and revision != settings.revision:
                raise HTTPException(409, "剧情或关系已变化，请刷新后再试")
            yield db, settings

    def revoke(db, settings, action, note=None, *, editing=False):
        sources = [note.source_message_id] if note else []
        if action == "all":
            # A snapshot can contain the source chat but predate the note.
            sources = [
                n.source_message_id
                for n in story_notes(db, settings.user_id, settings.character_id)
            ]
        event = ledger.record_story(
            settings.user_id,
            settings.character_id,
            action,
            note_id=note.id if note else None,
            sources=sources,
        )
        apply_story_event(db, event, editing=editing)

    @router.get("")
    def view_story(
        character_id: str, conversation_id: str | None = None, uid=Depends(authenticate)
    ):
        with managed(uid, character_id, conversation_id, archived=True) as (db, settings):
            return _view(db, settings, conversation_id)

    @router.patch("")
    def switch_story(
        character_id: str,
        body: Switch,
        conversation_id: str | None = None,
        uid=Depends(authenticate),
    ):
        with managed(
            uid, character_id, conversation_id, body.revision, archived=not body.enabled
        ) as (db, settings):
            if settings.enabled != body.enabled:
                if body.enabled:
                    settings.enabled = True
                    settings.revision += 1
                    bump_context_epoch(db, uid)
                else:
                    revoke(db, settings, "pause")
            return _view(db, settings, conversation_id)

    @router.post("/notes", status_code=201)
    def create_story_note(
        character_id: str,
        body: NewNote,
        conversation_id: str | None = None,
        uid=Depends(authenticate),
    ):
        with managed(uid, character_id, conversation_id, body.revision) as (db, settings):
            if not settings.enabled:
                raise HTTPException(409, "请先开启剧情记忆")
            cid = settings.character_id
            source = db.scalar(_sources(uid, cid).where(Message.id == body.source_message_id))
            if not source or (conversation_id and source.conversation_id != conversation_id):
                raise HTTPException(404, "请选择本角色已完成的对话原文")
            notes = story_notes(db, uid, cid)
            if len(notes) >= NOTE_LIMIT:
                raise HTTPException(409, "最多保存 30 条剧情约定，请先清理旧约定")
            if any(note.source_message_id == source.id for note in notes):
                raise HTTPException(409, "这条原文已经保存，请直接编辑约定")
            db.add(
                StoryNote(
                    user_id=uid,
                    character_id=cid,
                    conversation_id=source.conversation_id,
                    source_message_id=source.id,
                    content=body.content,
                    expires_at=_expiry(body.ttl_days),
                )
            )
            settings.revision += 1
            bump_context_epoch(db, uid)
            return _view(db, settings, conversation_id)

    @router.patch("/notes/{note_id}")
    def edit_story_note(
        character_id: str,
        note_id: str,
        body: NoteEdit,
        conversation_id: str | None = None,
        uid=Depends(authenticate),
    ):
        with managed(uid, character_id, conversation_id, body.revision) as (db, settings):
            note = _owned_note(db, settings, note_id)
            if body.content == note.content and (
                body.ttl_days is None or (body.ttl_days == 0 and note.expires_at is None)
            ):
                return _view(db, settings, conversation_id)
            revoke(db, settings, "note", note, editing=True)
            note.content = body.content
            note.updated_at = time.time()
            note.revision += 1
            if body.ttl_days is not None:
                note.expires_at = _expiry(body.ttl_days)
                note.expired = False
            return _view(db, settings, conversation_id)

    @router.delete("/notes/{note_id}")
    def delete_story_note(
        character_id: str,
        note_id: str,
        revision: int = Query(ge=0),
        conversation_id: str | None = None,
        uid=Depends(authenticate),
    ):
        with managed(uid, character_id, conversation_id, revision, archived=True) as (db, settings):
            note = _owned_note(db, settings, note_id)
            revoke(db, settings, "note", note)
            return _view(db, settings, conversation_id)

    @router.post("/reset")
    def reset_story(
        character_id: str,
        body: Reset,
        conversation_id: str | None = None,
        uid=Depends(authenticate),
    ):
        with managed(uid, character_id, conversation_id, body.revision, archived=True) as (
            db,
            settings,
        ):
            revoke(db, settings, body.target)
            return _view(db, settings, conversation_id)

    app.include_router(router)
