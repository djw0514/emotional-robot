import time

from fastapi import Depends, HTTPException, Query
from sqlalchemy import select

from .characters import (
    CHARACTER_FIELDS,
    as_character,
    as_persona,
    bump_context_epoch,
    create_character,
    delete_character,
    ensure_user_characters,
    get_persona,
    list_characters,
    lock_user,
    patch_character,
    resolve_character,
)
from .feature_schemas import (
    BindingInput,
    CardImport,
    CharacterInput,
    CharacterPatch,
    EntryInput,
    EntryPatch,
    PersonaPatch,
    WorldbookInput,
    WorldbookPatch,
)
from .memory import owned
from .models import CharacterVersion, Worldbook, WorldbookEntry
from .worldbook import (
    as_entry,
    as_worldbook,
    bind_books,
    create_book,
    create_entry,
    delete_book,
    delete_entry,
    entry_owned,
    patch_book,
    patch_entry,
)


def _fallback_book_name(character_name):
    # Leave room for the suffix in the 100-character worldbook name limit.
    return character_name[:96] + "的世界书"


def install_character_routes(app, factory, authenticate):
    @app.get("/v1/characters")
    def characters(user_id=Depends(authenticate)):
        with factory.begin() as session:
            ensure_user_characters(session, user_id)
            return list_characters(session, user_id)

    @app.post("/v1/characters", status_code=201)
    def new_character(body: CharacterInput, user_id=Depends(authenticate)):
        with factory.begin() as session:
            return as_character(session, create_character(session, user_id, body))

    # Static import path must precede the variable character ID path.
    @app.post("/v1/characters/import", status_code=201)
    def import_card(body: CardImport, user_id=Depends(authenticate)):
        card = body.card
        if (
            card.get("spec") != "chara_card_v2"
            or str(card.get("spec_version")) != "2.0"
            or not isinstance(card.get("data"), dict)
        ):
            raise HTTPException(422, "仅支持 Character Card V2 JSON 核心子集")
        data = card["data"]
        try:
            fields = CharacterInput.model_validate(
                {key: data[key] for key in CHARACTER_FIELDS if key in data} | {"mode": "roleplay"}
            )
        except ValueError:
            raise HTTPException(422, "角色卡字段无效") from None
        warnings = []
        if data.get("system_prompt") or data.get("post_history_instructions"):
            warnings.append("system_prompt/post_history_instructions 已忽略，不覆盖应用规则")
        if data.get("extensions") or data.get("alternate_greetings"):
            warnings.append("扩展和备用开场白已忽略，不执行")
        book_data = data.get("character_book")
        parsed_entries = []
        book_input = None
        if book_data is not None:
            if (
                not isinstance(book_data, dict)
                or not isinstance(book_data.get("entries", []), list)
                or len(book_data.get("entries", [])) > 100
            ):
                raise HTTPException(422, "内嵌世界书格式无效或条目过多")
            if book_data.get("recursive_scanning"):
                warnings.append("不支持递归扫描，已关闭")
            try:
                book_input = WorldbookInput(
                    name=book_data.get("name") or _fallback_book_name(fields.name),
                    scan_depth=book_data.get("scan_depth", 8),
                    token_budget=book_data.get("token_budget", 1200),
                )
                for index, entry in enumerate(book_data.get("entries", [])):
                    if not isinstance(entry, dict):
                        raise ValueError("invalid entry")
                    if entry.get("use_regex") or entry.get("selective") or entry.get("extensions"):
                        warnings.append(f"条目{index + 1}仅导入字面关键词，未执行高级激活规则")
                    parsed_entries.append(
                        EntryInput(
                            title=entry.get("name") or entry.get("comment") or f"条目{index + 1}",
                            keywords=entry.get("keys", entry.get("keywords", [])),
                            content=entry.get("content", ""),
                            enabled=entry.get("enabled", True),
                            constant=entry.get("constant", False),
                            priority=entry.get("insertion_order", entry.get("priority", 100)),
                        )
                    )
            except (ValueError, TypeError):
                raise HTTPException(422, "内嵌世界书字段不在支持范围") from None
        metadata = {
            "creator": str(data.get("creator", ""))[:200],
            "character_version": str(data.get("character_version", ""))[:100],
            "import_warnings": warnings,
        }
        with factory.begin() as session:
            item = create_character(session, user_id, fields, metadata=metadata)
            if book_input:
                book = create_book(session, user_id, book_input)
                for entry in parsed_entries:
                    create_entry(session, user_id, book, entry)
                bind_books(
                    session,
                    user_id,
                    item,
                    BindingInput(revision=item.revision, worldbook_ids=[book.id]),
                )
            return {"character": as_character(session, item), "warnings": warnings}

    @app.get("/v1/characters/{character_id}")
    def character(character_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            return as_character(
                session, resolve_character(session, user_id, character_id, allow_archived=True)
            )

    @app.patch("/v1/characters/{character_id}")
    def edit_character(character_id: str, body: CharacterPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            # A completed preset check no longer locks the user. Serialize writes
            # before lookup so deletion cannot race the subsequent revision check.
            lock_user(session, user_id)
            item = resolve_character(session, user_id, character_id, allow_archived=True)
            return as_character(session, patch_character(session, user_id, item, body))

    @app.delete("/v1/characters/{character_id}")
    def remove_character(
        character_id: str,
        revision: int = Query(ge=1),
        replacement_id: str | None = None,
        user_id=Depends(authenticate),
    ):
        with factory.begin() as session:
            lock_user(session, user_id)
            item = resolve_character(session, user_id, character_id, allow_archived=True)
            return delete_character(session, user_id, item, revision, replacement_id)

    @app.get("/v1/characters/{character_id}/versions")
    def character_history(character_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            item = resolve_character(session, user_id, character_id, allow_archived=True)
            return [
                {"revision": row.revision, "fields": row.fields, "created_at": row.created_at}
                for row in session.scalars(
                    select(CharacterVersion)
                    .where(CharacterVersion.character_id == item.id)
                    .order_by(CharacterVersion.revision.desc())
                )
            ]

    @app.put("/v1/characters/{character_id}/worldbooks")
    def character_books(character_id: str, body: BindingInput, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            item = resolve_character(session, user_id, character_id)
            bind_books(session, user_id, item, body)
            return as_character(session, item)

    @app.get("/v1/characters/{character_id}/export")
    def export_card(character_id: str, user_id=Depends(authenticate)):
        with factory.begin() as session:
            item = resolve_character(session, user_id, character_id, allow_archived=True)
            data = {key: getattr(item, key) for key in CHARACTER_FIELDS if key != "mode"}
            data.update(
                {
                    "creator_notes": "私人角色扮演卡；仅支持核心子集，示例对话为原创。",
                    "system_prompt": "",
                    "post_history_instructions": "",
                    "alternate_greetings": [],
                    "tags": [],
                    "creator": item.metadata_json.get("creator", ""),
                    "character_version": item.metadata_json.get(
                        "character_version", str(item.revision)
                    ),
                    "extensions": {},
                }
            )
            ids = as_character(session, item)["worldbook_ids"]
            if ids:
                books = [owned(session, Worldbook, key, user_id) for key in ids]
                entries = []
                for book in books:
                    for entry in session.scalars(
                        select(WorldbookEntry).where(WorldbookEntry.book_id == book.id)
                    ):
                        entries.append(
                            {
                                "id": len(entries),
                                "keys": entry.keywords,
                                "secondary_keys": [],
                                "content": entry.content,
                                "enabled": entry.enabled and book.enabled,
                                "insertion_order": entry.priority,
                                "case_sensitive": False,
                                "name": entry.title,
                                "constant": entry.constant,
                                "selective": False,
                                "extensions": {},
                            }
                        )
                data["character_book"] = {
                    "name": books[0].name if len(books) == 1 else _fallback_book_name(item.name),
                    "scan_depth": max(book.scan_depth for book in books),
                    "token_budget": min(sum(book.token_budget for book in books), 8000),
                    "recursive_scanning": False,
                    "extensions": {},
                    "entries": entries,
                }
            return {"spec": "chara_card_v2", "spec_version": "2.0", "data": data}

    @app.get("/v1/worldbooks")
    def worldbooks(user_id=Depends(authenticate)):
        with factory.begin() as session:
            ensure_user_characters(session, user_id)
            return [
                as_worldbook(session, row, include_entries=False)
                for row in session.scalars(
                    select(Worldbook)
                    .where(Worldbook.user_id == user_id)
                    .order_by(Worldbook.created_at)
                )
            ]

    @app.post("/v1/worldbooks", status_code=201)
    def new_book(body: WorldbookInput, user_id=Depends(authenticate)):
        with factory.begin() as session:
            return as_worldbook(session, create_book(session, user_id, body))

    @app.get("/v1/worldbooks/{book_id}")
    def book_detail(book_id: str, user_id=Depends(authenticate)):
        with factory() as session:
            return as_worldbook(session, owned(session, Worldbook, book_id, user_id))

    @app.patch("/v1/worldbooks/{book_id}")
    def edit_book(book_id: str, body: WorldbookPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            book = owned(session, Worldbook, book_id, user_id)
            return as_worldbook(session, patch_book(session, user_id, book, body))

    @app.delete("/v1/worldbooks/{book_id}")
    def remove_book(book_id: str, revision: int = Query(ge=1), user_id=Depends(authenticate)):
        with factory.begin() as session:
            book = owned(session, Worldbook, book_id, user_id)
            delete_book(session, user_id, book, revision)
            return {"id": book_id, "status": "deleted"}

    @app.post("/v1/worldbooks/{book_id}/entries", status_code=201)
    def new_entry(book_id: str, body: EntryInput, user_id=Depends(authenticate)):
        with factory.begin() as session:
            book = owned(session, Worldbook, book_id, user_id)
            return as_entry(create_entry(session, user_id, book, body))

    @app.patch("/v1/worldbooks/{book_id}/entries/{entry_id}")
    def edit_entry(book_id: str, entry_id: str, body: EntryPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            book = owned(session, Worldbook, book_id, user_id)
            return as_entry(
                patch_entry(session, user_id, book, entry_owned(session, book, entry_id), body)
            )

    @app.delete("/v1/worldbooks/{book_id}/entries/{entry_id}")
    def remove_entry(
        book_id: str, entry_id: str, revision: int = Query(ge=1), user_id=Depends(authenticate)
    ):
        with factory.begin() as session:
            book = owned(session, Worldbook, book_id, user_id)
            delete_entry(session, user_id, book, entry_owned(session, book, entry_id), revision)
            return {"id": entry_id, "status": "deleted"}

    @app.get("/v1/persona")
    def persona(user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            return as_persona(get_persona(session, user_id))

    @app.patch("/v1/persona")
    def edit_persona(body: PersonaPatch, user_id=Depends(authenticate)):
        with factory.begin() as session:
            lock_user(session, user_id)
            row = get_persona(session, user_id)
            if row.revision != body.revision:
                raise HTTPException(409, "用户资料已变化，请刷新")
            changes = body.model_dump(exclude_unset=True, exclude={"revision"})
            if any(value is None for value in changes.values()):
                raise HTTPException(422, "用户资料字段不能为 null")
            if "name" in changes:
                row.name = changes["name"]
                row.name_explicit = bool(row.name)
            if "description" in changes:
                row.description = changes["description"]
            row.revision += 1
            row.updated_at = time.time()
            bump_context_epoch(session, user_id)
            return as_persona(row)
