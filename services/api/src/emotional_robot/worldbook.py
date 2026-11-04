import time

from fastapi import HTTPException
from sqlalchemy import delete, select

from .characters import bump_context_epoch, lock_user
from .feature_schemas import EntryInput
from .memory import owned
from .models import CharacterWorldbook, Worldbook, WorldbookEntry


def as_entry(item):
    return {
        key: getattr(item, key)
        for key in (
            "id",
            "book_id",
            "title",
            "keywords",
            "content",
            "enabled",
            "constant",
            "priority",
            "revision",
            "created_at",
            "updated_at",
        )
    }


def as_worldbook(session, item, *, include_entries=True):
    result = {
        key: getattr(item, key)
        for key in (
            "id",
            "name",
            "scan_depth",
            "token_budget",
            "revision",
            "enabled",
            "created_at",
            "updated_at",
        )
    }
    if include_entries:
        result["entries"] = [
            as_entry(entry)
            for entry in session.scalars(
                select(WorldbookEntry)
                .where(WorldbookEntry.book_id == item.id)
                .order_by(WorldbookEntry.priority.desc(), WorldbookEntry.id)
            )
        ]
    return result


def entry_owned(session, book, entry_id):
    row = session.scalar(
        select(WorldbookEntry).where(
            WorldbookEntry.id == entry_id, WorldbookEntry.book_id == book.id
        )
    )
    if row is None:
        raise HTTPException(404, "条目不存在")
    return row


def check_revision(row, revision):
    if row.revision != revision:
        raise HTTPException(409, "内容已变化，请刷新")


def touch_book(book):
    book.revision += 1
    book.updated_at = time.time()


def create_book(session, user_id, body):
    lock_user(session, user_id)
    book = Worldbook(user_id=user_id, **body.model_dump())
    session.add(book)
    session.flush()
    bump_context_epoch(session, user_id)
    return book


def patch_book(session, user_id, book, body):
    lock_user(session, user_id)
    session.refresh(book)
    check_revision(book, body.revision)
    for key, value in body.model_dump(exclude_unset=True, exclude={"revision"}).items():
        if value is None:
            raise HTTPException(422, "字段不能为 null")
        setattr(book, key, value)
    touch_book(book)
    bump_context_epoch(session, user_id)
    return book


def delete_book(session, user_id, book, revision):
    lock_user(session, user_id)
    session.refresh(book)
    check_revision(book, revision)
    session.execute(delete(CharacterWorldbook).where(CharacterWorldbook.book_id == book.id))
    session.execute(delete(WorldbookEntry).where(WorldbookEntry.book_id == book.id))
    session.delete(book)
    bump_context_epoch(session, user_id)


def create_entry(session, user_id, book, body):
    lock_user(session, user_id)
    session.refresh(book)
    entry = WorldbookEntry(book_id=book.id, **body.model_dump())
    session.add(entry)
    touch_book(book)
    session.flush()
    bump_context_epoch(session, user_id)
    return entry


def patch_entry(session, user_id, book, entry, body):
    lock_user(session, user_id)
    session.refresh(book)
    session.refresh(entry)
    check_revision(entry, body.revision)
    changes = body.model_dump(exclude_unset=True, exclude={"revision"})
    if any(value is None for value in changes.values()):
        raise HTTPException(422, "字段不能为 null")
    combined = {key: getattr(entry, key) for key in EntryInput.model_fields}
    combined.update(changes)
    try:
        validated = EntryInput.model_validate(combined)
    except ValueError:
        raise HTTPException(422, "普通条目需要有效关键词") from None
    for key, value in validated.model_dump().items():
        setattr(entry, key, value)
    entry.revision += 1
    entry.updated_at = time.time()
    touch_book(book)
    bump_context_epoch(session, user_id)
    return entry


def delete_entry(session, user_id, book, entry, revision):
    lock_user(session, user_id)
    session.refresh(book)
    session.refresh(entry)
    check_revision(entry, revision)
    session.delete(entry)
    touch_book(book)
    bump_context_epoch(session, user_id)


def bind_books(session, user_id, character, body):
    lock_user(session, user_id)
    session.refresh(character)
    check_revision(character, body.revision)
    ids = list(dict.fromkeys(body.worldbook_ids))
    for book_id in ids:
        owned(session, Worldbook, book_id, user_id)
    session.execute(
        delete(CharacterWorldbook).where(CharacterWorldbook.character_id == character.id)
    )
    for book_id in ids:
        session.add(CharacterWorldbook(character_id=character.id, book_id=book_id))
    character.revision += 1
    character.updated_at = time.time()
    from .characters import record_version

    record_version(session, character)
    bump_context_epoch(session, user_id)


def activate_entries(session, user_id, character_id, history):
    """Return eligible candidates and audit metadata; PromptBuilder applies budgets.

    history is chronological, contains this user message, and excludes deleted or
    otherwise unusable messages. No recursion through memory/summary/entry text.
    """
    books = list(
        session.scalars(
            select(Worldbook)
            .join(CharacterWorldbook, CharacterWorldbook.book_id == Worldbook.id)
            .where(Worldbook.user_id == user_id, CharacterWorldbook.character_id == character_id)
            .order_by(Worldbook.id)
        )
    )
    results = []
    for book in books:
        window = history[-book.scan_depth :]
        texts = [
            str(message.get("content", "")).casefold()
            for message in window
            if message.get("role") in ("user", "assistant")
        ]
        source_ids = [message["id"] for message in window if message.get("id")]
        for item in session.scalars(
            select(WorldbookEntry).where(WorldbookEntry.book_id == book.id)
        ):
            matches = [
                keyword
                for keyword in item.keywords
                if keyword.strip() and any(keyword.casefold() in text for text in texts)
            ]
            reason = (
                "disabled"
                if not book.enabled or not item.enabled
                else "constant"
                if item.constant
                else "keyword"
                if matches
                else "not_matched"
            )
            results.append(
                {
                    **as_entry(item),
                    "book_revision": book.revision,
                    "book_name": book.name,
                    "token_budget": book.token_budget,
                    "scan_depth": book.scan_depth,
                    "matched_keywords": matches,
                    "source_message_ids": source_ids,
                    "eligible": reason in ("constant", "keyword"),
                    "activation_reason": reason,
                }
            )
    return sorted(results, key=lambda row: (-row["priority"], row["id"]))
