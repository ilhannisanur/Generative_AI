import asyncio

import pytest

from app.schemas.events import AgentRef, AgentTextDelta, Event, RunFailed, RunFinished
from app.schemas.run import RunCreate
from app.store import events as events_store
from app.store import runs
from app.store.db import create_tables
from app.store.events import append_event, stream_events

pytestmark = pytest.mark.anyio

ENGINEER = AgentRef(role="engineer", instance=1)


@pytest.fixture(autouse=True)
def tables() -> None:
    create_tables()


def _run_id() -> str:
    return runs.create_run(RunCreate(idea="A tiny calculator library")).id


def _text(text: str) -> AgentTextDelta:
    return AgentTextDelta(type="agent_text_delta", text=text)


async def _collect(run_id: str, after_seq: int) -> list[Event]:
    return [event async for event in stream_events(run_id, after_seq)]


async def test_seq_starts_at_one_per_run() -> None:
    first, second = _run_id(), _run_id()
    a = await append_event(first, ENGINEER, _text("a"))
    b = await append_event(first, None, _text("b"))
    c = await append_event(second, None, _text("c"))

    assert (a.seq, b.seq, c.seq) == (1, 2, 1)
    assert a.agent == ENGINEER
    assert b.agent is None
    assert a.timestamp.tzinfo is not None


async def test_concurrent_appends_get_unique_ordered_seqs() -> None:
    run_id = _run_id()
    texts = [f"chunk {i}" for i in range(40)]

    stream = asyncio.create_task(_collect(run_id, 0))
    await asyncio.sleep(0.05)  # let the stream subscribe
    events = await asyncio.gather(*(append_event(run_id, ENGINEER, _text(t)) for t in texts))
    await append_event(run_id, None, RunFinished(type="run_finished", status="succeeded"))
    streamed = await asyncio.wait_for(stream, timeout=5)

    assert sorted(event.seq for event in events) == list(range(1, 41))
    assert [event.seq for event in streamed] == list(range(1, 42))
    # Each streamed event is exactly the one stored with that seq.
    by_seq = {event.seq: event for event in events}
    for event in streamed[:-1]:
        assert event == by_seq[event.seq]


async def test_stream_replays_after_seq_then_goes_live() -> None:
    run_id = _run_id()
    for text in ("one", "two", "three"):
        await append_event(run_id, ENGINEER, _text(text))

    stream = stream_events(run_id, 1)
    replayed = [await anext(stream), await anext(stream)]
    live_append = asyncio.create_task(append_event(run_id, ENGINEER, _text("four")))
    live = await asyncio.wait_for(anext(stream), timeout=5)
    await live_append
    await append_event(run_id, None, RunFailed(type="run_failed", reason="Budget reached"))
    final = await asyncio.wait_for(anext(stream), timeout=5)

    assert [event.seq for event in replayed] == [2, 3]
    assert live.seq == 4
    assert final.payload == RunFailed(type="run_failed", reason="Budget reached")
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


async def test_stream_of_finished_run_ends_after_replay() -> None:
    run_id = _run_id()
    await append_event(run_id, ENGINEER, _text("done"))
    await append_event(run_id, None, RunFinished(type="run_finished", status="succeeded"))

    assert [event.seq for event in await _collect(run_id, 0)] == [1, 2]
    assert [event.seq for event in await _collect(run_id, 1)] == [2]


async def test_stream_ends_at_once_when_caller_has_the_final_event() -> None:
    run_id = _run_id()
    await append_event(run_id, None, RunFinished(type="run_finished", status="cancelled"))

    assert await asyncio.wait_for(_collect(run_id, 1), timeout=5) == []


async def test_interrupted_runs_fail_on_startup() -> None:
    active = _run_id()
    waiting = _run_id()
    runs.update_run(waiting, status="waiting_for_user", open_gate="spec")
    asking = _run_id()
    runs.update_run(asking, status="waiting_for_user")
    accepting = _run_id()
    runs.update_run(accepting, status="waiting_for_user", open_gate="final", phase="done")
    done = _run_id()
    runs.update_run(done, status="succeeded", phase="done")

    failed = await runs.fail_interrupted_runs()

    assert sorted(failed) == sorted([active, waiting, asking])
    for run_id in (active, waiting, asking):
        run = runs.get_run(run_id)
        assert run is not None
        assert run.status == "failed"
        assert run.open_gate is None
        assert run.finished_at is not None
        assert run.failure_reason == runs.INTERRUPTED_REASON
        events = await _collect(run_id, 0)
        assert [event.payload for event in events] == [
            RunFailed(type="run_failed", reason=runs.INTERRUPTED_REASON)
        ]
    finished = runs.get_run(done)
    assert finished is not None
    assert finished.status == "succeeded"
    # Its work is done; only the user's acceptance is missing, so it keeps waiting.
    kept = runs.get_run(accepting)
    assert kept is not None
    assert (kept.status, kept.open_gate) == ("waiting_for_user", "final")
    assert events_store._stored_after(accepting, 0) == []
