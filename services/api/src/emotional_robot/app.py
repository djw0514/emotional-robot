import ipaddress
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select, tuple_

from .character_routes import install_character_routes
from .characters import (
    bump_context_epoch,
    ensure_user_characters,
    get_context_epoch,
    lock_user,
    resolve_character,
)
from .chat_runs import RUN_SECONDS, available_conversation, prepare_turn
from .chat_stream import ChatStreamingResponse
from .config import Settings
from .db import make_database
from .deepseek_web import supports_web
from .embeddings import make_embedder
from .ledger import DeletionLedger, replay_deletions
from .memory import add_memory, as_memory, bump_epoch, owned, patch_memory, request_deletion
from .message_deletion import request_message_deletion
from .model_check import check_model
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
    UserModelKeyVersion,
    WebReference,
)
from .prompt_builder import input_limits
from .providers import CompatibleProvider, make_provider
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
from .state_engine import initial_state, normalize_state, state_label
from .story_routes import install_story_routes
from .turn_options import read_options
from .worker import Worker, cancel_pending_extractions


def create_app(settings: Settings | None = None, provider=None, embedder=None):
    settings = settings or Settings()
    # Explicitly injected providers are for isolated tests/evaluation. Live compatible
    # requests always resolve the authenticated user's credential; never the .env key.
    provider = provider or (make_provider(settings) if settings.provider == "demo" else None)
    engine, factory = make_database(settings.database_url)
    embedder = embedder or make_embedder(settings)
    retriever = Retriever(embedder, settings.semantic_min_score)
    ledger = DeletionLedger(settings.deletion_ledger_path)
    key_store = ModelKeyStore(factory, settings.model_key_file, ledger=ledger)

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
        if request.method == "POST" and request.url.path.endswith("/messages"):
            # FastAPI's default validation payload can echo the submitted text.
            return JSONResponse(status_code=422, content={"detail": "消息格式或长度不符合要求"})
        return await request_validation_exception_handler(request, exc)

    def authenticate_with_version(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> tuple[str, int]:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(401, "需要登录凭据", headers={"WWW-Authenticate": "Bearer"})
        with factory.begin() as session:
            # Read both values in one snapshot. Rotation can invalidate a request
            # even before the provider is resolved or the account lock is taken.
            row = session.execute(
                select(User, UserModelKeyVersion.version)
                .outerjoin(UserModelKeyVersion, UserModelKeyVersion.user_id == User.id)
                .where(User.token_hash == token_digest(credentials.credentials))
            ).one_or_none()
            if not row or (row.User.is_demo and row.User.token_hash != active_demo_hash):
                raise HTTPException(401, "登录凭据无效", headers={"WWW-Authenticate": "Bearer"})
            ensure_user_characters(session, row.User.id)
            return row.User.id, row.version or 0

    async def authenticate(identity=Depends(authenticate_with_version)) -> str:
        return identity[0]

    install_character_routes(app, factory, authenticate)
    install_story_routes(app, factory, authenticate, ledger)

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
    async def save_model_key(
        request: Request, body: ModelKeyInput, identity=Depends(authenticate_with_version)
    ):
        user_id, expected_version = identity
        require_key_management(request, user_id)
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
    def delete_model_key(request: Request, identity=Depends(authenticate_with_version)):
        user_id, expected_version = identity
        require_key_management(request, user_id)
        try:
            key_store.delete(user_id, expected_version=expected_version)
        except KeyVersionConflict:
            raise HTTPException(409, "model_key_changed") from None
        except (KeyStoreError, OSError):
            raise HTTPException(503, "model_key_storage_unavailable") from None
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
                "chat_tools_version": 1,
                "web_search_enabled": settings.provider == "compatible"
                and not user.is_demo
                and supports_web(settings),
                "private_turn_enabled": True,
                "provider": settings.provider,
            }

    @app.patch("/v1/memory-settings")
    def memory_settings(body: SettingsPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            user = session.get(User, user_id)
            # A database upgraded while paused can still contain old extractions.
            if not user.memory_enabled or not body.memory_enabled:
                cancel_pending_extractions(session, user_id)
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
    def conversations(
        character_id: str | None = None, before_id: str | None = None, user_id=Depends(authenticate)
    ):
        with factory() as session:
            stmt = select(Conversation).where(
                Conversation.user_id == user_id, Conversation.deleted.is_(False)
            )
            if character_id:
                character = resolve_character(session, user_id, character_id, allow_archived=True)
                stmt = stmt.where(Conversation.character_id == character.id)
            if before_id is not None:
                anchor = available_conversation(session, before_id, user_id)
                if character_id and anchor.character_id != character.id:
                    raise HTTPException(404, "会话不存在")
                stmt = stmt.where(
                    tuple_(Conversation.created_at, Conversation.id)
                    < (anchor.created_at, anchor.id)
                )
            return [
                conversation_view(c)
                for c in session.scalars(
                    stmt.order_by(Conversation.created_at.desc(), Conversation.id.desc()).limit(100)
                )
            ]

    @app.get("/v1/conversations/{conversation_id}/receipts/{client_id}")
    def receipt(conversation_id: str, client_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            available_conversation(session, conversation_id, user_id)
            row = session.execute(
                select(ChatRun.status, ChatRun.created_at).where(
                    ChatRun.user_id == user_id,
                    ChatRun.conversation_id == conversation_id,
                    ChatRun.client_id == client_id,
                )
            ).first()
            if not row:
                return {"status": "unknown"}
            if row.status == "running" and row.created_at <= time.time() - RUN_SECONDS:
                return {"status": "interrupted"}
            return {"status": row.status}

    @app.get("/v1/conversations/{conversation_id}/limits")
    def limits(conversation_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            chat = available_conversation(session, conversation_id, user_id)
            card = resolve_character(session, user_id, chat.character_id, allow_archived=True)
            persona = session.get(Persona, user_id)
            return input_limits(
                {
                    "name": card.name,
                    "description": card.description,
                    "personality": card.personality,
                    "mode": chat.mode,
                },
                {
                    "name": (persona.name if persona else "") or session.get(User, user_id).name,
                    "name_explicit": bool(persona and persona.name_explicit),
                },
                settings.model_context_tokens,
            )

    @app.get("/v1/deletion-preview")
    def deletion_preview(user_id=Depends(authenticate)):
        # The current message/real-memory deletion policy clears all assistant echoes.
        with factory() as session:
            chats, replies = session.execute(
                select(
                    func.count(func.distinct(Message.conversation_id)), func.count(Message.id)
                ).where(
                    Message.user_id == user_id,
                    Message.role == "assistant",
                    Message.deleted.is_(False),
                    Message.content != "",
                )
            ).one()
            return {"conversation_count": chats, "reply_count": replies}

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
        before_id: str | None = None,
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
            stmt = select(Message).where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.deleted.is_(False),
            )
            if before_id is not None:
                anchor = owned(session, Message, before_id, user_id)
                if anchor.conversation_id != conversation_id or anchor.deleted:
                    raise HTTPException(404, "消息不存在")
                stmt = stmt.where(
                    tuple_(Message.created_at, Message.id) < (anchor.created_at, anchor.id)
                )
            rows = list(
                session.scalars(
                    stmt.order_by(Message.created_at.desc(), Message.id.desc()).limit(200)
                )
            )
            ids = [m.id for m in rows if m.origin == "web_reply" and m.content]
            references = (
                dict(
                    session.execute(
                        select(WebReference.message_id, WebReference.sources).where(
                            WebReference.user_id == user_id, WebReference.message_id.in_(ids)
                        )
                    ).all()
                )
                if ids
                else {}
            )
            return [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content or "[内容已清除]",
                    "created_at": m.created_at,
                    "origin": m.origin,
                    **({"sources": references[m.id]} if m.id in references else {}),
                    **({"reply_completed": True} if m.id == completed_id and m.content else {}),
                }
                for m in reversed(rows)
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
                stmt.order_by(Memory.pinned.desc(), Memory.updated_at.desc(), Memory.id.desc())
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
    def chat(conversation_id: str, body: MessageInput, identity=Depends(authenticate_with_version)):
        user_id, expected_version = identity
        options = read_options(body)
        if options.web and (settings.provider != "compatible" or not supports_web(settings)):
            raise HTTPException(409, "web_disabled")
        user_provider = provider_for_user(user_id)
        if options.web and (
            not isinstance(user_provider, CompatibleProvider)
            or not supports_web(user_provider.settings)
        ):
            raise HTTPException(409, "web_disabled")
        turn = prepare_turn(
            factory,
            settings,
            retriever,
            user_id,
            conversation_id,
            body,
            options,
            expected_credential_version=expected_version,
        )
        return ChatStreamingResponse(factory, turn, user_provider)

    return app
