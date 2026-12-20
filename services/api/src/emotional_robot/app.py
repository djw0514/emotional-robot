import asyncio
import ipaddress
import json
import time
from contextlib import aclosing, asynccontextmanager

import anyio
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select, update

from .character_routes import install_character_routes
from .characters import (
    bump_context_epoch,
    character_fields,
    ensure_user_characters,
    get_context_epoch,
    resolve_character,
)
from .config import Settings
from .db import make_database
from .embeddings import make_embedder
from .ledger import DeletionLedger, replay_deletions
from .memory import add_memory, as_memory, bump_epoch, owned, patch_memory, request_deletion
from .message_deletion import request_message_deletion
from .model_check import check_model, failure_code
from .model_keys import KeyStoreError, KeyVersionConflict, ModelKeyStore
from .models import (
    CharacterState,
    ChatRun,
    Conversation,
    Memory,
    MemoryEvidence,
    MemoryVersion,
    Message,
    Persona,
    Task,
    User,
)
from .prompt_builder import PromptBudgetError, build_prompt
from .providers import CompatibleProvider, ProviderError, make_provider
from .retrieval import Retriever
from .schemas import (
    ConversationInput,
    MemoryInput,
    MemoryPatch,
    MessageInput,
    ModelKeyInput,
    ScenePatch,
    SettingsPatch,
)
from .security import seed_demo, token_digest
from .state_engine import initial_state, normalize_state, state_label, update_state
from .summaries import as_summary, refresh_summary
from .worker import Worker
from .worldbook import activate_entries


class ChatStreamingResponse(StreamingResponse):
    def __init__(self, iterator, close_run):
        super().__init__(
            iterator,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.close_run = close_run

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A disconnect can cancel send() while the iterator is suspended at
            # yield, including before its first event. Close both the iterator
            # and its database run even when no exception reaches events().
            try:
                with anyio.CancelScope(shield=True):
                    await self.body_iterator.aclose()
            finally:
                self.close_run()


def create_app(settings: Settings | None = None, provider=None, embedder=None):
    settings = settings or Settings()
    # Explicitly injected providers are for isolated tests/evaluation. Live compatible
    # requests always resolve the authenticated user's credential; never the .env key.
    provider = provider or (make_provider(settings) if settings.provider == "demo" else None)
    engine, factory = make_database(settings.database_url)
    embedder = embedder or make_embedder(settings)
    retriever = Retriever(embedder, settings.semantic_min_score)
    ledger = DeletionLedger(settings.deletion_ledger_path)
    key_store = ModelKeyStore(factory, settings.model_key_file)

    def provider_for_user(user_id):
        if provider is not None:
            return provider
        try:
            key = key_store.get(user_id)
        except KeyStoreError:
            raise HTTPException(503, "model_key_storage_unavailable") from None
        if key is None:
            raise HTTPException(409, "model_key_required")
        return app.state.provider_factory(settings.model_copy(update={"model_api_key": key}))

    worker = Worker(
        factory,
        provider,
        settings.worker_poll_seconds,
        embedder=embedder,
        provider_resolver=provider_for_user,
    )

    @asynccontextmanager
    async def lifespan(_):
        replay_deletions(factory, ledger)
        if settings.demo_mode:
            with factory.begin() as session:
                seed_demo(session, settings.demo_token.get_secret_value())
        if settings.auto_worker:
            worker.start()
        yield
        worker.stop()
        engine.dispose()

    app = FastAPI(title="Emotional Robot", version="0.1.0", lifespan=lifespan)
    app.state.factory, app.state.worker, app.state.settings = factory, worker, settings
    app.state.retriever, app.state.ledger = retriever, ledger
    app.state.key_store = key_store
    app.state.model_key_probe = check_model
    app.state.provider_factory = CompatibleProvider
    bearer = HTTPBearer(auto_error=False)
    # Old demo rows remain in the database after the configured token changes.
    # Only the currently configured demo account may authenticate.
    active_demo_hash = (
        token_digest(settings.demo_token.get_secret_value()) if settings.demo_mode else None
    )

    @app.exception_handler(RequestValidationError)
    async def redact_key_validation(request: Request, exc: RequestValidationError):
        if request.url.path == "/v1/model-settings":
            return JSONResponse(status_code=422, content={"detail": "model_key_invalid"})
        return await request_validation_exception_handler(request, exc)

    def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(401, "需要登录凭据", headers={"WWW-Authenticate": "Bearer"})
        with factory.begin() as session:
            user = session.scalar(
                select(User).where(User.token_hash == token_digest(credentials.credentials))
            )
            if not user or (user.is_demo and user.token_hash != active_demo_hash):
                raise HTTPException(401, "登录凭据无效", headers={"WWW-Authenticate": "Bearer"})
            ensure_user_characters(session, user.id)
            return user.id

    def lock_user(session, user_id):
        # Portable write lock, including SQLite where SELECT FOR UPDATE is ignored.
        session.execute(
            update(User).where(User.id == user_id).values(memory_epoch=User.memory_epoch)
        )

    install_character_routes(app, factory, authenticate)

    def available_conversation(session, conversation_id, user_id):
        item = owned(session, Conversation, conversation_id, user_id)
        if item.deleted:
            raise HTTPException(404, "会话已删除")
        return item

    def conversation_view(item):
        return {
            key: getattr(item, key)
            for key in ("id", "title", "character_id", "mode", "scene", "scene_revision")
        }

    def secure_key_transport(request: Request) -> bool:
        if request.url.scheme == "https":
            return True
        try:
            return (
                request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
            )
        except ValueError:
            return False

    def model_settings_view(request: Request, user_id: str) -> dict:
        with factory() as session:
            user = session.get(User, user_id)
            allowed = settings.provider == "compatible" and not user.is_demo
        return {
            "configured": key_store.configured(user_id),
            "provider": settings.provider,
            "model": settings.model_name,
            "can_configure": allowed,
            "requires_https": not secure_key_transport(request),
        }

    def require_key_management(request: Request, user_id: str):
        with factory() as session:
            if session.get(User, user_id).is_demo:
                raise HTTPException(403, "model_settings_demo_user")
        if settings.provider != "compatible":
            raise HTTPException(409, "model_settings_unavailable")
        if not secure_key_transport(request):
            raise HTTPException(400, "model_settings_https_required")

    @app.get("/v1/model-settings")
    def model_settings(request: Request, user_id=Depends(authenticate)):
        return model_settings_view(request, user_id)

    @app.put("/v1/model-settings")
    async def save_model_key(request: Request, body: ModelKeyInput, user_id=Depends(authenticate)):
        require_key_management(request, user_id)
        expected_version = key_store.version(user_id)
        result = await app.state.model_key_probe(
            settings.model_copy(update={"model_api_key": body.api_key})
        )
        if not result["ok"]:
            status, code = {
                "invalid_api_key": (400, "model_key_invalid"),
                "insufficient_balance": (402, "model_key_insufficient_balance"),
            }.get(result.get("error"), (502, "model_key_verification_failed"))
            raise HTTPException(status, code)
        try:
            key_store.save(user_id, body.api_key, expected_version=expected_version)
        except KeyVersionConflict:
            raise HTTPException(409, "model_key_changed") from None
        except (KeyStoreError, OSError):
            raise HTTPException(503, "model_key_storage_unavailable") from None
        return model_settings_view(request, user_id)

    @app.delete("/v1/model-settings")
    def delete_model_key(request: Request, user_id=Depends(authenticate)):
        require_key_management(request, user_id)
        key_store.delete(user_id)
        return model_settings_view(request, user_id)

    @app.get("/healthz")
    def health():
        return {
            "status": "ok",
            "provider": settings.provider,
            "demo_mode": settings.demo_mode,
            "retrieval": "hybrid" if embedder else "keyword",
        }

    @app.get("/v1/me")
    def me(user_id=Depends(authenticate)):
        with factory() as session:
            user = session.get(User, user_id)
            return {
                "id": user.id,
                "name": user.name,
                "memory_enabled": user.memory_enabled,
                "provider": settings.provider,
            }

    @app.patch("/v1/memory-settings")
    def memory_settings(body: SettingsPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            user = session.get(User, user_id)
            user.memory_enabled = body.memory_enabled
            bump_epoch(session, user_id)
            return {"memory_enabled": user.memory_enabled}

    @app.post("/v1/conversations", status_code=201)
    def new_conversation(body: ConversationInput, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            character = resolve_character(session, user_id, body.character_id, create_legacy=True)
            item = Conversation(
                user_id=user_id,
                character_id=character.id,
                title=body.title,
                mode=body.mode or character.mode,
                greeting_initialized=True,
            )
            session.add(item)
            session.flush()
            if character.first_mes:
                from .prompt_builder import expand_templates

                persona = session.get(Persona, user_id)
                username = (
                    persona.name if persona and persona.name else session.get(User, user_id).name
                )
                greeting = expand_templates(character.first_mes, character.name, username)
                session.add(
                    Message(
                        user_id=user_id,
                        conversation_id=item.id,
                        role="assistant",
                        content=greeting,
                        memory_allowed=False,
                        origin="character_greeting",
                    )
                )
            return conversation_view(item)

    @app.get("/v1/conversations")
    def conversations(character_id: str | None = None, user_id=Depends(authenticate)):
        with factory() as session:
            stmt = select(Conversation).where(
                Conversation.user_id == user_id, Conversation.deleted.is_(False)
            )
            if character_id:
                character = resolve_character(session, user_id, character_id, allow_archived=True)
                stmt = stmt.where(Conversation.character_id == character.id)
            return [
                conversation_view(c)
                for c in session.scalars(stmt.order_by(Conversation.created_at.desc()).limit(100))
            ]

    @app.get("/v1/conversations/{conversation_id}")
    def conversation_detail(conversation_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            return conversation_view(available_conversation(session, conversation_id, user_id))

    @app.patch("/v1/conversations/{conversation_id}/scene")
    def scene(conversation_id: str, body: ScenePatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            item = available_conversation(session, conversation_id, user_id)
            if item.scene_revision != body.revision:
                raise HTTPException(409, "会话场景已变化，请刷新")
            item.scene, item.scene_revision = body.scene, item.scene_revision + 1
            bump_context_epoch(session, user_id)
            return conversation_view(item)

    @app.delete("/v1/conversations/{conversation_id}/messages/{message_id}", status_code=202)
    def delete_message(conversation_id: str, message_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            available_conversation(session, conversation_id, user_id)
            item = owned(session, Message, message_id, user_id)
            if item.conversation_id != conversation_id:
                raise HTTPException(404, "消息不存在")
            return request_message_deletion(session, user_id, [item.id], [], ledger)

    @app.delete("/v1/conversations/{conversation_id}", status_code=202)
    def delete_conversation(conversation_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            item = available_conversation(session, conversation_id, user_id)
            return request_message_deletion(session, user_id, [], [item.id], ledger)

    @app.delete("/v1/conversations", status_code=202)
    def delete_all_conversations(user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            ids = list(
                session.scalars(
                    select(Conversation.id).where(
                        Conversation.user_id == user_id, Conversation.deleted.is_(False)
                    )
                )
            )
            return request_message_deletion(session, user_id, [], ids, ledger)

    def manifest_view(session, run, user_id):
        if (
            run.status != "completed"
            or run.memory_epoch != session.get(User, user_id).memory_epoch
            or run.context_epoch != get_context_epoch(session, user_id)
        ):
            return {"worldbook_entries": [], "memory_ids": [], "sections": [], "stale": True}
        return run.prompt_manifest

    @app.get("/v1/conversations/{conversation_id}/context")
    def last_context(conversation_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            available_conversation(session, conversation_id, user_id)
            run = session.scalar(
                select(ChatRun)
                .where(ChatRun.user_id == user_id, ChatRun.conversation_id == conversation_id)
                .order_by(ChatRun.created_at.desc())
                .limit(1)
            )
            return (
                manifest_view(session, run, user_id)
                if run
                else {"worldbook_entries": [], "memory_ids": [], "sections": []}
            )

    @app.get("/v1/chat-runs/{run_id}/context")
    def run_context(run_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            return manifest_view(session, owned(session, ChatRun, run_id, user_id), user_id)

    @app.get("/v1/characters/{character_id}/state")
    def role_state(character_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            character = resolve_character(session, user_id, character_id, allow_archived=True)
            row = session.get(CharacterState, (user_id, character.id))
            values = normalize_state(row.values if row else {})
            return {
                "values": values,
                "revision": row.revision if row else 0,
                "label": state_label(values),
            }

    @app.post("/v1/characters/{character_id}/state/reset")
    def reset_role_state(character_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            character = resolve_character(session, user_id, character_id)
            row = session.get(CharacterState, (user_id, character.id))
            if row is None:
                row = CharacterState(
                    user_id=user_id, character_id=character.id, values=initial_state()
                )
                session.add(row)
            else:
                row.values, row.revision = initial_state(), row.revision + 1
                row.updated_at = time.time()
            bump_context_epoch(session, user_id)
            session.flush()
            return {
                "values": row.values,
                "revision": row.revision,
                "label": state_label(row.values),
            }

    @app.get("/v1/conversations/{conversation_id}/messages")
    def messages(
        conversation_id: str,
        check_client_id: str | None = Query(None, min_length=1, max_length=100),
        user_id=Depends(authenticate),
    ):
        with factory() as session:
            available_conversation(session, conversation_id, user_id)
            # The stream may disconnect after commit but before the client receives
            # "completed". Confirm only the requested turn, never infer it from text.
            completed_id = None
            if check_client_id:
                completed_id = session.scalar(
                    select(ChatRun.user_message_id).where(
                        ChatRun.user_id == user_id,
                        ChatRun.conversation_id == conversation_id,
                        ChatRun.client_id == check_client_id,
                        ChatRun.status == "completed",
                    )
                )
            rows = session.scalars(
                select(Message)
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                    Message.deleted.is_(False),
                )
                .order_by(Message.created_at.desc())
                .limit(200)
            )
            return [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content or "[内容已清除]",
                    "created_at": m.created_at,
                    "origin": m.origin,
                    **({"reply_completed": True} if m.id == completed_id and m.content else {}),
                }
                for m in reversed(list(rows))
            ]

    @app.post("/v1/memories", status_code=201)
    def new_memory(body: MemoryInput, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            character = resolve_character(session, user_id, body.character_id, create_legacy=True)
            return as_memory(
                add_memory(
                    session,
                    user_id,
                    **body.model_dump(exclude={"character_id"}),
                    character_id=character.id,
                    index_model=retriever.model_id,
                )
            )

    @app.get("/v1/memories")
    def memories(
        character_id: str = "companion",
        status: str = Query("active", pattern="^(active|candidate|superseded|all)$"),
        query: str = "",
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        user_id=Depends(authenticate),
    ):
        query_vector = retriever.prepare(query) if query else None
        with factory() as session:
            character_id = resolve_character(session, user_id, character_id, allow_archived=True).id
            if query:
                return {
                    **retriever.search(
                        session, user_id, character_id, query, min(limit, 20), vector=query_vector
                    ),
                    "offset": 0,
                }
            stmt = select(Memory).where(
                Memory.user_id == user_id,
                Memory.character_id == character_id,
                Memory.status != "deleted",
            )
            if status != "all":
                stmt = stmt.where(Memory.status == status)
            rows = session.scalars(
                stmt.order_by(Memory.pinned.desc(), Memory.updated_at.desc())
                .offset(offset)
                .limit(limit)
            )
            return {"items": [as_memory(m) for m in rows], "offset": offset}

    @app.get("/v1/memories/{memory_id}")
    def memory_detail(memory_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            item = owned(session, Memory, memory_id, user_id)
            if item.status == "deleted":
                raise HTTPException(404, "资源不存在")
            result = as_memory(item)
            result["versions"] = [
                {
                    "revision": v.revision,
                    "content": v.content,
                    "reason": v.reason,
                    "created_at": v.created_at,
                }
                for v in session.scalars(
                    select(MemoryVersion)
                    .where(MemoryVersion.memory_id == item.id)
                    .order_by(MemoryVersion.revision)
                )
            ]
            result["evidence"] = [
                {
                    "id": m.id,
                    "content": m.content or "[来源已清除]",
                    "conversation_id": m.conversation_id,
                }
                for m in session.scalars(
                    select(Message)
                    .join(MemoryEvidence, MemoryEvidence.message_id == Message.id)
                    .where(MemoryEvidence.memory_id == item.id, Message.user_id == user_id)
                )
            ]
            return result

    @app.patch("/v1/memories/{memory_id}")
    def edit_memory(memory_id: str, body: MemoryPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            return as_memory(
                patch_memory(
                    session,
                    owned(session, Memory, memory_id, user_id),
                    body,
                    index_model=retriever.model_id,
                )
            )

    @app.delete("/v1/memories/{memory_id}", status_code=202)
    def delete_memory(memory_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            task = request_deletion(
                session, owned(session, Memory, memory_id, user_id), ledger=ledger
            )
            return {
                "id": task.id,
                "status": task.status,
                "affected_memory_count": len(task.payload["memory_ids"]),
            }

    @app.get("/v1/deletion-jobs/{job_id}")
    def deletion_job(job_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            task = owned(session, Task, job_id, user_id)
            if task.kind != "delete":
                raise HTTPException(404, "资源不存在")
            return {
                "id": task.id,
                "status": task.status,
                "scope": "online_database",
                "error_code": task.error_code,
            }

    @app.get("/v1/tasks")
    def tasks(user_id=Depends(authenticate)):
        with factory() as session:
            return [
                {
                    "id": t.id,
                    "kind": t.kind,
                    "status": t.status,
                    "attempts": t.attempts,
                    "error_code": t.error_code,
                }
                for t in session.scalars(
                    select(Task)
                    .where(Task.user_id == user_id)
                    .order_by(Task.created_at.desc())
                    .limit(100)
                )
            ]

    @app.get("/v1/memory-export")
    def export(user_id=Depends(authenticate)):
        with factory() as session:
            return {
                "format_version": 1,
                "memories": [
                    as_memory(m)
                    for m in session.scalars(
                        select(Memory).where(Memory.user_id == user_id, Memory.status != "deleted")
                    )
                ],
            }

    @app.post("/v1/tasks/{task_id}/retry")
    def retry_task(task_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            task = owned(session, Task, task_id, user_id)
            if task.status != "failed":
                raise HTTPException(409, "仅失败任务可以重试")
            task.status, task.attempts, task.available_at, task.error_code = "pending", 0, 0, None
            return {"id": task.id, "status": task.status}

    @app.post("/v1/conversations/{conversation_id}/messages")
    def chat(conversation_id: str, body: MessageInput, user_id=Depends(authenticate)):
        user_provider = provider_for_user(user_id)
        with factory() as preview:
            mode = available_conversation(preview, conversation_id, user_id).mode
        query_vector = retriever.prepare(body.content) if mode == "companion" else None
        with factory.begin() as session:
            lock_user(session, user_id)
            conversation = available_conversation(session, conversation_id, user_id)
            character = resolve_character(session, user_id, conversation.character_id)
            user = session.get(User, user_id)
            context_epoch = get_context_epoch(session, user_id)
            run = session.scalar(
                select(ChatRun).where(
                    ChatRun.conversation_id == conversation_id, ChatRun.client_id == body.client_id
                )
            )
            replay = False
            if run:
                source = session.get(Message, run.user_message_id)
                if source.content != body.content:
                    raise HTTPException(409, "此请求编号已用于其他消息")
                if (
                    run.status != "completed"
                    or run.memory_epoch != user.memory_epoch
                    or run.context_epoch != context_epoch
                ):
                    raise HTTPException(409, "此请求进行中、已中断或记忆已变化，请刷新后重新发送")
                replay = True
            else:
                # Runs lost to disconnects or crashes cannot block a conversation forever.
                session.execute(
                    update(ChatRun)
                    .where(
                        ChatRun.conversation_id == conversation_id,
                        ChatRun.status == "running",
                        ChatRun.created_at < time.time() - 180,
                    )
                    .values(status="interrupted")
                )
                if session.scalar(
                    select(func.count())
                    .select_from(ChatRun)
                    .where(ChatRun.conversation_id == conversation_id, ChatRun.status == "running")
                ):
                    raise HTTPException(409, "请等待当前回复结束或取消后再发送")
                message = Message(
                    conversation_id=conversation_id,
                    user_id=user_id,
                    client_id=body.client_id,
                    role="user",
                    content=body.content,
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
            run_id, epoch, saved_content = run.id, run.memory_epoch, run.content
            memory_rows = (
                [
                    as_memory(m)
                    for m in session.scalars(
                        select(Memory).where(
                            Memory.id.in_(run.memory_ids),
                            Memory.user_id == user_id,
                            Memory.status == "active",
                        )
                    )
                ]
                if replay
                else retriever.search(
                    session, user_id, conversation.character_id, body.content, vector=query_vector
                )["items"]
                if conversation.mode == "companion"
                else []
            )
            memory_refs = [
                {
                    "id": m["id"],
                    "content": m["content"],
                    "revision": m["revision"],
                    "predicate": m["predicate"],
                }
                for m in memory_rows
            ]
            history = list(
                session.scalars(
                    select(Message)
                    .where(
                        Message.conversation_id == conversation_id,
                        Message.context_allowed.is_(True),
                        Message.deleted.is_(False),
                    )
                    .order_by(Message.created_at.desc())
                    .limit(200)
                )
            )
            history.reverse()
            recent = [
                {
                    "id": item.id,
                    "role": item.role,
                    "content": item.content,
                    "created_at": item.created_at,
                    "origin": item.origin,
                }
                for item in history
            ]
            character_data = {
                **character_fields(character),
                "id": character.id,
                "revision": character.revision,
                "mode": conversation.mode,
            }
            persona = session.get(Persona, user_id)
            persona_data = (
                {
                    "name": persona.name or user.name,
                    "description": persona.description,
                    "revision": persona.revision,
                    "name_explicit": getattr(persona, "name_explicit", False),
                }
                if persona
                else {"name": user.name}
            )
            state = session.get(CharacterState, (user_id, character.id))
            state_values = update_state(state.values if state else {}, body.content)
            summary = refresh_summary(session, user_id, conversation, context_epoch)
            try:
                bundle = build_prompt(
                    character=character_data,
                    history=[{"id": run.user_message_id, "role": "user", "content": body.content}]
                    if replay
                    else recent[-20:],
                    world_entries=activate_entries(session, user_id, character.id, recent),
                    memories=memory_refs,
                    persona=persona_data,
                    scene=conversation.scene,
                    summary=as_summary(summary) if summary else None,
                    state=state_values,
                    context_epoch=context_epoch,
                )
            except PromptBudgetError:
                raise HTTPException(422, "上下文超出预算，请缩短本条消息或角色设定") from None
            if not replay:
                included = set(bundle.manifest["memory_ids"])
                memory_refs = [item for item in memory_refs if item["id"] in included]
                run.prompt_manifest = bundle.manifest
                session.flush()

        def valid():
            with factory() as session:
                return (
                    session.get(User, user_id).memory_epoch == epoch
                    and get_context_epoch(session, user_id) == context_epoch
                )

        def finish(status, content=""):
            with factory.begin() as session:
                lock_user(session, user_id)
                current = session.get(ChatRun, run_id)
                if current.status != "running":
                    return False
                if (
                    session.get(User, user_id).memory_epoch != epoch
                    or get_context_epoch(session, user_id) != context_epoch
                ):
                    current.status = "invalidated"
                    return False
                current.status, current.content = status, content
                if status == "completed":
                    current.memory_ids = [m["id"] for m in memory_refs]
                    session.add(
                        Message(
                            conversation_id=conversation_id,
                            user_id=user_id,
                            role="assistant",
                            content=content,
                            memory_allowed=False,
                        )
                    )
                    role_state = session.get(CharacterState, (user_id, character.id))
                    values = state_values
                    if role_state is None:
                        session.add(
                            CharacterState(
                                user_id=user_id, character_id=character.id, values=values
                            )
                        )
                    else:
                        role_state.values, role_state.revision = values, role_state.revision + 1
                        role_state.updated_at = time.time()
                return True

        async def events():
            sequence = 0

            def encode(event, data):
                nonlocal sequence
                sequence += 1
                payload = {"request_id": run_id, "sequence": sequence, **data}
                return f"id: {run_id}:{sequence}\nevent: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

            output = []
            try:
                yield encode("accepted", {"replayed": replay})
                if not valid():
                    raise ProviderError("context_changed")
                if replay:
                    if not valid():
                        raise ProviderError("context_changed")
                    yield encode("token", {"text": saved_content})
                else:
                    upstream = (
                        user_provider.stream_messages(
                            bundle.messages, history=recent, memories=memory_refs
                        )
                        if isinstance(user_provider, CompatibleProvider)
                        else user_provider.stream(recent, memory_refs)
                    )
                    async with aclosing(upstream) as stream:
                        async for token in stream:
                            if not valid():
                                raise ProviderError("context_changed")
                            output.append(token)
                            yield encode("token", {"text": token})
                    if not finish("completed", "".join(output)):
                        raise ProviderError("context_changed")
                yield encode(
                    "completed",
                    {"memory_ids": [m["id"] for m in memory_refs], "context_epoch": context_epoch},
                )
            except asyncio.CancelledError:
                if not replay:
                    finish("cancelled")
                raise
            except Exception as exc:
                if not replay:
                    finish("failed")
                balance_error = failure_code(exc) == "insufficient_balance"
                yield encode(
                    "error",
                    {
                        "code": "model_balance_insufficient"
                        if balance_error
                        else "response_interrupted",
                        "message": "模型账户余额不足，请核对余额或更换 API Key。"
                        if balance_error
                        else "回复中断，请检查连接或刷新记忆后重试。",
                    },
                )

        def close_run():
            if not replay:
                finish("cancelled")

        return ChatStreamingResponse(events(), close_run)

    return app
