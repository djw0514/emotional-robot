import time
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from .feature_schemas import CharacterInput
from .models import (
    Character,
    CharacterPresetReceipt,
    CharacterState,
    CharacterVersion,
    CharacterWorldbook,
    ContextVersion,
    Conversation,
    Memory,
    Persona,
    User,
    Worldbook,
    WorldbookEntry,
)

CHARACTER_FIELDS = (
    "name",
    "description",
    "personality",
    "scenario",
    "first_mes",
    "mes_example",
    "mode",
)


def lock_user(session, user_id):
    session.execute(update(User).where(User.id == user_id).values(memory_epoch=User.memory_epoch))


def get_context_epoch(session, user_id):
    row = session.get(ContextVersion, user_id)
    return row.epoch if row else 0


def bump_context_epoch(session, user_id):
    lock_user(session, user_id)
    row = session.get(ContextVersion, user_id)
    if row is None:
        row = ContextVersion(user_id=user_id, epoch=0, characters_initialized=False)
        session.add(row)
    row.epoch += 1
    session.flush()
    return row.epoch


def character_fields(item):
    return {field: getattr(item, field) for field in CHARACTER_FIELDS}


def record_version(session, item):
    session.flush()
    session.add(
        CharacterVersion(
            character_id=item.id, revision=item.revision, fields=character_fields(item)
        )
    )


def as_character(session, item):
    return {
        "id": item.id,
        "legacy_key": item.legacy_key,
        **character_fields(item),
        "revision": item.revision,
        "is_default": item.is_default,
        "archived": item.archived,
        "worldbook_ids": list(
            session.scalars(
                select(CharacterWorldbook.book_id)
                .where(CharacterWorldbook.character_id == item.id)
                .order_by(CharacterWorldbook.book_id)
            )
        ),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "metadata": item.metadata_json,
    }


def _legacy_character(session, user_id, key):
    row = session.scalar(
        select(Character).where(Character.user_id == user_id, Character.legacy_key == key)
    )
    if row is None:
        row = Character(
            user_id=user_id,
            legacy_key=key,
            name="心伴" if key == "companion" else key,
            description="温和、坦诚的 AI 陪伴助手。",
            mode="companion",
        )
        session.add(row)
        session.flush()
        record_version(session, row)
    return row


def _migrate_legacy_scope(session, user_id, key, character):
    for model in (Conversation, Memory):
        session.execute(
            update(model)
            .where(model.user_id == user_id, model.character_id == key)
            .values(character_id=character.id)
        )


def _install_preset(session, user_id, preset_key, load_preset, *, make_default=False):
    """Install once per user; a receipt survives card deletion and archival."""
    if session.get(CharacterPresetReceipt, (user_id, preset_key)) is not None:
        return False
    existing = session.scalar(
        select(Character).where(Character.user_id == user_id, Character.preset_key == preset_key)
    )
    if existing is None:
        preset = load_preset()
        fields = CharacterInput.model_validate(
            {key: preset[key] for key in CHARACTER_FIELDS if key in preset}
        )
        item = Character(
            user_id=user_id,
            **fields.model_dump(exclude={"is_default"}),
            preset_key=preset_key,
            is_default=make_default,
            metadata_json=preset.get("metadata", {}),
        )
        session.add(item)
        session.flush()
        record_version(session, item)
        book_data = preset.get("character_book", {})
        if book_data.get("entries"):
            from .feature_schemas import EntryInput, WorldbookInput

            book_input = WorldbookInput.model_validate(
                {
                    key: book_data[key]
                    for key in ("name", "scan_depth", "token_budget", "enabled")
                    if key in book_data
                }
            )
            book = Worldbook(user_id=user_id, **book_input.model_dump())
            session.add(book)
            session.flush()
            for value in book_data["entries"]:
                entry = EntryInput.model_validate(
                    {key: val for key, val in value.items() if key in EntryInput.model_fields}
                )
                session.add(WorldbookEntry(book_id=book.id, **entry.model_dump()))
            session.add(CharacterWorldbook(character_id=item.id, book_id=book.id))
    session.add(CharacterPresetReceipt(user_id=user_id, preset_key=preset_key))
    session.flush()
    return existing is None


def ensure_user_characters(session, user_id):
    lock_user(session, user_id)
    version = session.get(ContextVersion, user_id)
    if version is None:
        version = ContextVersion(user_id=user_id, epoch=0, characters_initialized=False)
        session.add(version)
        session.flush()
    first_initialization = not version.characters_initialized
    if first_initialization:
        keys = {"companion"}
        for model in (Conversation, Memory):
            keys.update(session.scalars(select(model.character_id).where(model.user_id == user_id)))
        for key in sorted(keys):
            existing = session.get(Character, key)
            if existing and existing.user_id == user_id:
                continue
            character = _legacy_character(session, user_id, key)
            _migrate_legacy_scope(session, user_id, key, character)
        version.characters_initialized = True
        session.flush()
    from .presets import load_isla_preset, load_reigen_preset

    changed = False
    for preset_key, load_preset in (("reigen", load_reigen_preset), ("isla", load_isla_preset)):
        has_default = session.scalar(
            select(Character.id)
            .where(
                Character.user_id == user_id,
                Character.is_default.is_(True),
                Character.archived.is_(False),
            )
            .limit(1)
        )
        changed |= _install_preset(
            session,
            user_id,
            preset_key,
            load_preset,
            make_default=first_initialization and preset_key == "reigen" and not has_default,
        )
    if changed:
        bump_context_epoch(session, user_id)


def resolve_character(session, user_id, key, *, create_legacy=False, allow_archived=False):
    ensure_user_characters(session, user_id)
    item = session.get(Character, key)
    if item is not None and item.user_id != user_id:
        raise HTTPException(404, "角色不存在")
    if item is None:
        item = session.scalar(
            select(Character).where(Character.user_id == user_id, Character.legacy_key == key)
        )
    if item is None and create_legacy:
        try:
            uuid.UUID(key)
        except ValueError:
            if len(key) <= 80 and key.strip():
                item = _legacy_character(session, user_id, key)
        # UUID-shaped IDs never create aliases, preventing cross-user ID takeover.
    if item is None:
        raise HTTPException(404, "角色不存在")
    if item.archived and not allow_archived:
        raise HTTPException(409, "角色已归档，请选择其他角色")
    if item.legacy_key:
        _migrate_legacy_scope(session, user_id, item.legacy_key, item)
    return item


def set_default(session, user_id, item):
    if item.archived:
        raise HTTPException(409, "归档角色不能设为默认")
    session.execute(update(Character).where(Character.user_id == user_id).values(is_default=False))
    item.is_default = True


def create_character(session, user_id, values, *, metadata=None):
    ensure_user_characters(session, user_id)
    item = Character(
        user_id=user_id, **values.model_dump(exclude={"is_default"}), metadata_json=metadata or {}
    )
    session.add(item)
    session.flush()
    if values.is_default:
        set_default(session, user_id, item)
    record_version(session, item)
    bump_context_epoch(session, user_id)
    return item


def patch_character(session, user_id, item, body):
    lock_user(session, user_id)
    session.refresh(item)
    if item.revision != body.revision:
        raise HTTPException(409, "角色已变化，请刷新")
    values = body.model_dump(exclude_unset=True, exclude={"revision"})
    if values.get("archived") and item.is_default:
        raise HTTPException(409, "请先指定其他默认角色")
    if values.get("archived") and values.get("is_default"):
        raise HTTPException(409, "归档角色不能设为默认")
    if values.get("is_default") is False and item.is_default:
        raise HTTPException(409, "请先指定其他默认角色")
    make_default = values.pop("is_default", False)
    for key, value in values.items():
        if value is None:
            raise HTTPException(422, "角色字段不能为 null")
        setattr(item, key, value)
    if make_default:
        set_default(session, user_id, item)
    item.revision += 1
    item.updated_at = time.time()
    record_version(session, item)
    bump_context_epoch(session, user_id)
    return item


def delete_character(session, user_id, item, revision, replacement_id=None):
    lock_user(session, user_id)
    session.refresh(item)
    if item.revision != revision:
        raise HTTPException(409, "角色已变化，请刷新")
    if item.is_default:
        if not replacement_id or replacement_id == item.id:
            raise HTTPException(409, "请先指定其他默认角色")
        replacement = resolve_character(session, user_id, replacement_id)
        set_default(session, user_id, replacement)
    referenced = any(
        session.scalar(
            select(model.id).where(model.user_id == user_id, model.character_id == item.id).limit(1)
        )
        for model in (Conversation, Memory)
    )
    if referenced:
        item.archived = True
        item.is_default = False
        item.revision += 1
        item.updated_at = time.time()
        record_version(session, item)
        result = {"id": item.id, "status": "archived", "revision": item.revision}
    else:
        session.execute(
            delete(CharacterWorldbook).where(CharacterWorldbook.character_id == item.id)
        )
        session.execute(delete(CharacterVersion).where(CharacterVersion.character_id == item.id))
        session.execute(delete(CharacterState).where(CharacterState.character_id == item.id))
        session.delete(item)
        result = {"id": item.id, "status": "deleted"}
    bump_context_epoch(session, user_id)
    return result


def get_persona(session, user_id):
    row = session.get(Persona, user_id)
    if row is None:
        user = session.get(User, user_id)
        row = Persona(user_id=user_id, name=user.name, description="")
        session.add(row)
        session.flush()
    return row


def as_persona(row):
    return {
        "name": row.name,
        "name_explicit": row.name_explicit,
        "description": row.description,
        "revision": row.revision,
    }
