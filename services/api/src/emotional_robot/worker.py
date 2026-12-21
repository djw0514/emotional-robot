import threading
import time

from sqlalchemy import and_, case, or_, select, update

from .memory import extraction_result, purge_deleted
from .models import Memory, Message, Task, User
from .retrieval import save_embedding

MAX_ATTEMPTS = 3
LEASE_SECONDS = 120


def cancel_pending_extractions(session, user_id: str) -> None:
    """Under the user's lock, finish outstanding extractions with no facts.

    Resuming only enables new messages. An old result or retry cannot reclaim
    its task, while explicit deletion and indexing remain independent.
    """
    session.execute(
        update(Task)
        .where(
            Task.user_id == user_id,
            Task.kind == "extract",
            Task.status.in_(("pending", "running", "failed")),
        )
        .values(status="completed", error_code=None, lease_until=0, available_at=0)
    )


class Worker:
    def __init__(
        self, factory, provider, interval: float = 0.5, *, embedder=None, provider_resolver=None
    ):
        self.factory, self.provider, self.interval = factory, provider, interval
        self.stop_event = threading.Event()
        self.thread = None
        self.embedder = embedder
        self.provider_resolver = provider_resolver

    def _extract(self, user_id, message_id, ownership):
        source = (
            select(Message.content)
            .join(User, User.id == Message.user_id)
            .join(Task, Task.user_id == User.id)
            .where(
                ownership,
                User.id == user_id,
                User.memory_enabled.is_(True),
                Message.id == message_id,
                Message.memory_allowed.is_(True),
                Message.deleted.is_(False),
            )
        )
        provider = self.provider
        if self.provider_resolver:
            # Do not resolve credentials for disabled or deleted sources.
            with self.factory() as session:
                if not session.scalar(source.with_only_columns(Message.id)):
                    return []
            provider = self.provider_resolver(user_id)
        # Credential resolution may have raced a pause or deletion. Read the
        # actual content only after that step and close the session before I/O.
        with self.factory() as session:
            content = session.scalar(source)
        return provider.extract(content) if content else []

    def run_once(self) -> bool:
        now = time.time()
        expired = and_(Task.status == "running", Task.lease_until < now)
        due = or_(
            and_(
                Task.status == "pending",
                Task.available_at <= now,
                Task.attempts < MAX_ATTEMPTS,
            ),
            expired,
        )
        with self.factory.begin() as session:
            # The idle path is read-only, including when all leases are live.
            task = session.execute(
                select(Task.id, Task.user_id, Task.kind, Task.payload, Task.attempts)
                .where(due)
                .order_by(case((Task.kind == "delete", 0), else_=1), Task.created_at, Task.id)
                .limit(1)
            ).first()
            if task is None:
                return False
            if task.attempts >= MAX_ATTEMPTS:
                session.execute(
                    update(Task)
                    .where(expired, Task.attempts >= MAX_ATTEMPTS)
                    .values(status="failed", error_code="lease_exhausted", lease_until=0)
                )
                return True
            attempt = task.attempts + 1
            lease_until = now + LEASE_SECONDS
            result = session.execute(
                update(Task)
                .where(Task.id == task.id, Task.attempts == task.attempts, due)
                .values(status="running", attempts=attempt, lease_until=lease_until)
            )
            if result.rowcount != 1:
                return True
        # Manual retry resets attempts, so include the specific lease as well.
        ownership = and_(
            Task.id == task.id,
            Task.status == "running",
            Task.attempts == attempt,
            Task.lease_until == lease_until,
        )
        payload, kind = task.payload, task.kind
        try:
            facts = []
            vector = None
            if kind == "extract":
                facts = self._extract(task.user_id, payload["message_id"], ownership)
            elif (
                kind == "index" and self.embedder and payload["model_id"] == self.embedder.model_id
            ):
                with self.factory() as session:
                    item = session.get(Memory, payload["memory_id"])
                    source = (
                        item.content
                        if item
                        and item.user_id == task.user_id
                        and item.status == "active"
                        and item.revision == payload["revision"]
                        else ""
                    )
                if source:
                    vector = self.embedder.documents([source])[0]
            with self.factory.begin() as session:
                # Match pause/retry lock order. The user UPDATE also serializes
                # SQLite writes, where SELECT FOR UPDATE has no effect.
                session.execute(
                    update(User)
                    .where(User.id == task.user_id)
                    .values(memory_epoch=User.memory_epoch)
                )
                task = session.scalar(select(Task).where(ownership).with_for_update())
                if task is None:
                    return True
                if kind == "delete":
                    purge_deleted(session, task)
                elif kind == "index":
                    if vector is not None:
                        save_embedding(session, task, vector, self.embedder)
                elif kind == "extract" and facts:
                    extraction_result(
                        session,
                        task,
                        facts,
                        index_model=self.embedder.model_id if self.embedder else None,
                    )
                task.status, task.lease_until, task.error_code = "completed", 0, None
        except Exception:
            with self.factory.begin() as session:
                session.execute(
                    update(Task)
                    .where(ownership)
                    .values(
                        status="failed" if attempt >= MAX_ATTEMPTS else "pending",
                        lease_until=0,
                        available_at=time.time() + min(60, 2**attempt),
                        error_code="processing_failed",
                    )
                )
        return True

    def start(self):
        def loop():
            idle_delay = self.interval
            max_idle = max(self.interval, min(2.0, self.interval * 4))
            while not self.stop_event.is_set():
                try:
                    worked = self.run_once()
                except Exception:
                    worked = False
                self.stop_event.wait(min(self.interval, 0.1) if worked else idle_delay)
                idle_delay = self.interval if worked else min(max_idle, idle_delay * 2)

        self.thread = threading.Thread(target=loop, name="memory-worker", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)
