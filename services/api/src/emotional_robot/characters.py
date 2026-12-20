import time
import uuid
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from .feature_schemas import CharacterInput, EntryInput, WorldbookInput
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
from .presets import DEFAULT_PRESET, PRESET_LOADERS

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


def _character_view(item, book_ids):
    return {
        "id": item.id,
        "legacy_key": item.legacy_key,
        **character_fields(item),
        "revision": item.revision,
        "is_default": item.is_default,
        "archived": item.archived,
        "worldbook_ids": book_ids,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "metadata": item.metadata_json,
    }


def as_character(session, item):
    book_ids = session.scalars(
        select(CharacterWorldbook.book_id)
        .where(CharacterWorldbook.character_id == item.id)
        .order_by(CharacterWorldbook.book_id)
    )
    return _character_view(item, list(book_ids))


def list_characters(session, user_id):
    """Read all bindings in one pass without duplicating the full text of each card."""
    cards = session.scalars(
        select(Character)
        .where(Character.user_id == user_id)
        .order_by(Character.is_default.desc(), Character.created_at, Character.id)
    ).all()
    bindings = defaultdict(list)
    for character_id, book_id in session.execute(
        select(CharacterWorldbook.character_id, CharacterWorldbook.book_id)
        .join(Character, Character.id == CharacterWorldbook.character_id)
        .where(Character.user_id == user_id)
        .order_by(CharacterWorldbook.book_id)
    ):
        bindings[character_id].append(book_id)
    return [_character_view(card, bindings[card.id]) for card in cards]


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


def _install_preset(session, user_id, preset_key, *, make_default):
    preset = PRESET_LOADERS[preset_key]()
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
    record_version(session, item)
    book_data = preset.get("character_book", {})
    if not book_data.get("entries"):
        return
    book_input = WorldbookInput.model_validate(
        {key: book_data[key] for key in WorldbookInput.model_fields if key in book_data}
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


def _installed_presets(session, user_id):
    # Receipts outlive the editable cards. A missing initialization flag still
    # requires the legacy conversation and memory migration, even with receipts.
    return set(
        session.scalars(
            select(CharacterPresetReceipt.preset_key)
            .join(ContextVersion, ContextVersion.user_id == CharacterPresetReceipt.user_id)
            .where(
                CharacterPresetReceipt.user_id == user_id,
                ContextVersion.characters_initialized.is_(True),
            )
        )
    )


def ensure_user_characters(session, user_id):
    if PRESET_LOADERS.keys() <= _installed_presets(session, user_id):
        return
    # Another login may have completed the installation while we waited.
    lock_user(session, user_id)
    version = session.get(ContextVersion, user_id, populate_existing=True)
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
    received = _installed_presets(session, user_id)
    missing = [key for key in PRESET_LOADERS if key not in received]
    if not missing:
        return
    existing = set(
        session.scalars(
            select(Character.preset_key).where(
                Character.user_id == user_id, Character.preset_key.in_(missing)
            )
        )
    )
    needs_default = first_initialization and not session.scalar(
        select(Character.id)
        .where(
            Character.user_id == user_id,
            Character.is_default.is_(True),
            Character.archived.is_(False),
        )
        .limit(1)
    )
    for key in missing:
        if key not in existing:
            _install_preset(
                session, user_id, key, make_default=needs_default and key == DEFAULT_PRESET
            )
        session.add(CharacterPresetReceipt(user_id=user_id, preset_key=key))
    if len(existing) < len(missing):
        version.epoch += 1
    session.flush()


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
    lock_user(session, user_id)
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
