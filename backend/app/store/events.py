"""The event log of every run: stored in order, then published to live subscribers.

Subscribers live in this process, so every append must happen on the event loop the
API serves on. That holds for the orchestrator, which runs as tasks on that loop.
"""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator

from sqlalchemy import func
from sqlmodel import Session, col, select

from app.schemas.events import AgentRef, Event, EventPayload
from app.store.db import get_engine
from app.store.tables import EventRow

# The last event of every run. A run emits nothing after it.
FINAL_EVENT_TYPES = frozenset({"run_finished", "run_failed"})

# Serializes appends per run, so `seq` has no gaps or duplicates and subscribers get
# events in `seq` order.
_append_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
# Live subscribers per run. Each queue gets every event appended while it is subscribed.
_subscribers: dict[str, set[asyncio.Queue[Event]]] = {}


def is_final(event: Event) -> bool:
    return event.payload.type in FINAL_EVENT_TYPES


def _to_event(row: EventRow) -> Event:
    return Event.model_validate(row, from_attributes=True)


def _insert(run_id: str, agent: AgentRef | None, payload: EventPayload) -> Event:
    with Session(get_engine()) as session:
        last_seq = session.exec(
            select(func.max(EventRow.seq)).where(EventRow.run_id == run_id)
        ).one()
        row = EventRow(
            run_id=run_id,
            seq=(last_seq or 0) + 1,
            agent=None if agent is None else agent.model_dump(mode="json"),
            payload=payload.model_dump(mode="json"),
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_event(row)


async def _append(run_id: str, agent: AgentRef | None, payload: EventPayload) -> Event:
    async with _append_locks[run_id]:
        event = await asyncio.to_thread(_insert, run_id, agent, payload)
        for queue in _subscribers.get(run_id, ()):
            queue.put_nowait(event)
    return event


async def append_event(run_id: str, agent: AgentRef | None, payload: EventPayload) -> Event:
    """Stores the event with the run's next `seq`, then publishes it to live subscribers."""
    # Shielded: once the row is being written, the event must also be published, even if
    # the caller is cancelled. Otherwise a live viewer would miss it until reconnecting.
    return await asyncio.shield(_append(run_id, agent, payload))


def _stored_after(run_id: str, after_seq: int) -> list[Event]:
    with Session(get_engine()) as session:
        rows = session.exec(
            select(EventRow)
            .where(EventRow.run_id == run_id, EventRow.seq > after_seq)
            .order_by(col(EventRow.seq))
        )
        return [_to_event(row) for row in rows]


def _last_stored(run_id: str) -> Event | None:
    with Session(get_engine()) as session:
        row = session.exec(
            select(EventRow).where(EventRow.run_id == run_id).order_by(col(EventRow.seq).desc())
        ).first()
        return None if row is None else _to_event(row)


async def stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
    """The run's stored events after `after_seq`, then live events as they are appended.

    No gaps and no duplicates. Ends after the run's final event, or at once if the caller
    already has it.
    """
    queue: asyncio.Queue[Event] = asyncio.Queue()
    # Subscribe before reading stored rows, so an event appended in between is not lost.
    # It may then arrive both ways; `seq` removes the duplicate.
    subscribers = _subscribers.setdefault(run_id, set())
    subscribers.add(queue)
    try:
        last_seq = after_seq
        for event in await asyncio.to_thread(_stored_after, run_id, after_seq):
            yield event
            last_seq = event.seq
            if is_final(event):
                return

        last = await asyncio.to_thread(_last_stored, run_id)
        if last is not None and is_final(last) and last.seq <= last_seq:
            return

        while True:
            event = await queue.get()
            if event.seq <= last_seq:
                continue
            yield event
            last_seq = event.seq
            if is_final(event):
                return
    finally:
        subscribers.discard(queue)
        if not subscribers:
            _subscribers.pop(run_id, None)
