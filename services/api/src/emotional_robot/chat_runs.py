"""Short, synchronous database transactions for preparing and committing a chat turn."""

import time
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import func, select, update

from .characters import character_fields, get_context_epoch, lock_user, resolve_character
from .memory import owned
from .models import (
    CharacterState,
    ChatRun,
    ContextVersion,
    Conversation,
    Memory,
    Message,
    Persona,
    Task,
    User,
)
from .prompt_builder import PromptBudgetError, build_prompt
from .state_engine import update_state
from .story import record_turn, story_context
from .summaries import SUMMARY_WINDOW, as_summary, refresh_summary
from .worldbook import activate_entries

# A hard lifetime shared by admission, upstream reads, token checks and commit.
RUN_SECONDS = 180


@dataclass(frozen=True)
class Turn:
    """A request-local snapshot. No session or attached ORM objects cross threads."""

    run_id: str
    user_id: str
    conversation_id: str
    character_id: str
    content: str
    memory_epoch: int
    context_epoch: int
    created_at: float
    memories: list[dict]
    history: list[dict] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    saved_content: str | None = None
    roleplay: bool = False
    track_relationship: bool = False
    story_expiry: float | None = None

    @property
    def replay(self):
        return self.saved_content is not None

    @property
    def memory_ids(self):
        return [item["id"] for item in self.memories]

    @property
    def deadline(self):
        return self.created_at + RUN_SECONDS


def available_conversation(session, conversation_id, user_id):
    item = owned(session, Conversation, conversation_id, user_id)
    if item.deleted:
        raise HTTPException(404, "会话已删除")
    return item


def _check_admission(session, conversation_id):
    running = (ChatRun.conversation_id == conversation_id, ChatRun.status == "running")
    cutoff = time.time() - RUN_SECONDS
    latest = session.scalar(
        select(ChatRun.created_at).where(*running).order_by(ChatRun.created_at.desc()).limit(1)
    )
    if latest is None:
        return
    if latest > cutoff:
        raise HTTPException(409, "请等待当前回复结束或取消后再发送")
    session.execute(
        update(ChatRun).where(*running, ChatRun.created_at <= cutoff).values(status="interrupted")
    )


def _replay(session, run, user, character_id, content, context_epoch, story_expiry):
    source = session.get(Message, run.user_message_id)
    if not source or source.content != content:
        raise HTTPException(409, "此请求编号已用于其他消息")
    if (
        run.status != "completed"
        or run.memory_epoch != user.memory_epoch
        or run.context_epoch != context_epoch
    ):
        raise HTTPException(409, "此请求进行中、已中断或记忆已变化，请刷新后重新发送")
    # Never rebuild a previous turn from today's history or update its summary.
    ids = (
        set(
            session.scalars(
                select(Memory.id).where(
                    Memory.id.in_(run.memory_ids),
                    Memory.user_id == user.id,
                    Memory.character_id == character_id,
                    Memory.status == "active",
                )
            )
        )
        if run.memory_ids
        else set()
    )
    return Turn(
        run_id=run.id,
        user_id=user.id,
        conversation_id=run.conversation_id,
        character_id=character_id,
        content=content,
        memory_epoch=user.memory_epoch,
        context_epoch=context_epoch,
        created_at=run.created_at,
        memories=[{"id": mid} for mid in run.memory_ids if mid in ids],
        saved_content=run.content,
        story_expiry=story_expiry,
    )


def _recent_messages(session, message):
    # Always append the current input last, even when timestamps coincide.
    rows = session.execute(
        select(Message.id, Message.role, Message.content, Message.created_at, Message.origin)
        .where(
            Message.conversation_id == message.conversation_id,
            Message.user_id == message.user_id,
            Message.id != message.id,
            Message.context_allowed.is_(True),
            Message.deleted.is_(False),
            Message.content != "",
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(SUMMARY_WINDOW - 1)
    ).mappings()
    history = [dict(row) for row in rows]
    history.reverse()
    history.append(
        {
            "id": message.id,
            "role": message.role,
            "content": message.content,
            "created_at": message.created_at,
            "origin": message.origin,
        }
    )
    return history


def _assemble(
    session, settings, user, character, conversation, run, history, memories, content, story
):
    persona = session.get(Persona, user.id)
    state = session.get(CharacterState, (user.id, character.id))
    # If the live window starts with an answer, leave it with the preceding
    # question for the excerpt. Otherwise both sides of this turn get dropped.
    start = max(0, len(history) - 20)
    if start and history[start]["role"] == "assistant" and history[start - 1]["role"] == "user":
        start += 1
    live = history[start:]
    summary = refresh_summary(
        session, user.id, conversation, run.context_epoch, recent=history, keep_recent=len(live)
    )
    try:
        return build_prompt(
            character={
                **character_fields(character),
                "id": character.id,
                "revision": character.revision,
                "mode": conversation.mode,
            },
            history=live,
            world_entries=activate_entries(session, user.id, character.id, history),
            memories=memories,
            story=story,
            persona={
                "name": persona.name or user.name,
                "description": persona.description,
                "revision": persona.revision,
                "name_explicit": getattr(persona, "name_explicit", False),
            }
            if persona
            else {"name": user.name},
            scene=conversation.scene,
            summary=as_summary(summary, recent=history) if summary else None,
            state=update_state(state.values if state else {}, content),
            context_epoch=run.context_epoch,
            model_context_tokens=settings.model_context_tokens,
        )
    except PromptBudgetError:
        raise HTTPException(422, "上下文超出预算，请缩短本条消息或角色设定") from None


def prepare_turn(factory, settings, retriever, user_id, conversation_id, body) -> Turn:
    key = (ChatRun.conversation_id == conversation_id, ChatRun.client_id == body.client_id)
    # Network embedding must not hold the user's write lock. Don't send a replay
    # or roleplay input to an embedding service. Recheck ownership and ID below.
    with factory() as preview:
        mode = available_conversation(preview, conversation_id, user_id).mode
        embed = (
            mode == "companion"
            and retriever.embedder is not None
            and preview.scalar(select(ChatRun.id).where(*key)) is None
        )
    vector = retriever.prepare(body.content) if embed else None
    with factory.begin() as session:
        lock_user(session, user_id)
        conversation = available_conversation(session, conversation_id, user_id)
        character = resolve_character(session, user_id, conversation.character_id)
        user = session.get(User, user_id)
        story = (
            story_context(session, user_id, character.id)
            if conversation.mode == "roleplay"
            else None
        )
        story_expiry = (
            min(
                (note["expires_at"] for note in story["notes"] if note["expires_at"] is not None),
                default=None,
            )
            if story
            else None
        )
        context_epoch = get_context_epoch(session, user_id)
        existing = session.scalar(select(ChatRun).where(*key))
        if existing:
            return _replay(
                session, existing, user, character.id, body.content, context_epoch, story_expiry
            )

        _check_admission(session, conversation_id)
        message = Message(
            conversation_id=conversation_id,
            user_id=user_id,
            client_id=body.client_id,
            role="user",
            content=body.content,
            # The current input is appended explicitly. Only a committed pair
            # may enter later roleplay history, even after a crash and retry.
            context_allowed=conversation.mode != "roleplay",
            memory_allowed=body.remember
            and user.memory_enabled
            and conversation.mode == "companion",
        )
        session.add(message)
        session.flush()
        if message.memory_allowed:
            session.add(
                Task(
                    user_id=user_id,
                    kind="extract",
                    dedupe_key=message.id,
                    payload={
                        "message_id": message.id,
                        "requires_confirmation": settings.provider != "demo",
                    },
                )
            )
        run = ChatRun(
            user_id=user_id,
            conversation_id=conversation_id,
            client_id=body.client_id,
            user_message_id=message.id,
            status="running",
            memory_epoch=user.memory_epoch,
            context_epoch=context_epoch,
        )
        session.add(run)
        session.flush()
        memories = []
        if conversation.mode == "companion":
            results = retriever.search(session, user_id, character.id, body.content, vector=vector)
            memories = [
                {key: row[key] for key in ("id", "content", "revision", "predicate")}
                for row in results["items"]
            ]
        history = _recent_messages(session, message)
        bundle = _assemble(
            session,
            settings,
            user,
            character,
            conversation,
            run,
            history,
            memories,
            body.content,
            story,
        )
        run.prompt_manifest = bundle.manifest
        included = set(bundle.manifest["memory_ids"])
        return Turn(
            run_id=run.id,
            user_id=user_id,
            conversation_id=conversation_id,
            character_id=character.id,
            content=body.content,
            memory_epoch=user.memory_epoch,
            context_epoch=context_epoch,
            created_at=run.created_at,
            memories=[item for item in memories if item["id"] in included],
            history=history,
            messages=bundle.messages,
            roleplay=conversation.mode == "roleplay",
            track_relationship=story is not None,
            story_expiry=story_expiry,
        )


def turn_valid(factory, turn):
    """One fresh snapshot for all revocation checks before each chunk."""
    stmt = (
        select(ChatRun.id)
        .join(User, User.id == ChatRun.user_id)
        .outerjoin(ContextVersion, ContextVersion.user_id == User.id)
        .where(
            ChatRun.id == turn.run_id,
            ChatRun.user_id == turn.user_id,
            ChatRun.status == ("completed" if turn.replay else "running"),
            User.memory_epoch == turn.memory_epoch,
            func.coalesce(ContextVersion.epoch, 0) == turn.context_epoch,
        )
    )
    if not turn.replay:
        stmt = stmt.where(ChatRun.created_at > time.time() - RUN_SECONDS)
    with factory() as session:
        return session.scalar(stmt) is not None and (
            turn.story_expiry is None or turn.story_expiry > time.time()
        )


def finish_turn(factory, turn, status, content=""):
    with factory.begin() as session:
        lock_user(session, turn.user_id)
        current = session.get(ChatRun, turn.run_id)
        if current is None or current.status != "running":
            return False
        if (
            session.get(User, turn.user_id).memory_epoch != turn.memory_epoch
            or get_context_epoch(session, turn.user_id) != turn.context_epoch
            or (turn.story_expiry is not None and turn.story_expiry <= time.time())
        ):
            current.status = "invalidated"
            return False
        if current.created_at <= time.time() - RUN_SECONDS:
            current.status = "interrupted"
            return False
        current.status, current.content = status, content
        if status == "completed":
            current.memory_ids = turn.memory_ids
            if turn.roleplay:
                session.execute(
                    update(Message)
                    .where(Message.id == current.user_message_id, Message.deleted.is_(False))
                    .values(context_allowed=True)
                )
            reply = Message(
                conversation_id=turn.conversation_id,
                user_id=turn.user_id,
                role="assistant",
                content=content,
                memory_allowed=False,
            )
            session.add(reply)
            if turn.track_relationship:
                record_turn(session, current, turn.character_id, reply)
            # A separate conversation may have updated this character since
            # prompt assembly. Apply this turn to the latest committed state.
            state = session.get(CharacterState, (turn.user_id, turn.character_id))
            values = update_state(state.values if state else {}, turn.content)
            if state is None:
                session.add(
                    CharacterState(
                        user_id=turn.user_id, character_id=turn.character_id, values=values
                    )
                )
            else:
                state.values, state.revision = values, state.revision + 1
                state.updated_at = values["updated_at"]
        return True
