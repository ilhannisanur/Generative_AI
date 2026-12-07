import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect, status

from app import orchestrator
from app.schemas.run import AnswersRequest, ApprovalRequest, Run, RunCreate, RunDetail
from app.store import runs
from app.store.events import stream_events

router = APIRouter(prefix="/runs")

RUN_NOT_FOUND = "This run does not exist."
# Application close code (4000-4999 range) sent when the run does not exist.
WS_RUN_NOT_FOUND = 4404

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "There is no run with this ID"}
}


def _request_errors(conflict: str, invalid: str | None = None) -> dict[int | str, dict[str, Any]]:
    responses = {**_NOT_FOUND, status.HTTP_409_CONFLICT: {"description": conflict}}
    if invalid is not None:
        responses[status.HTTP_400_BAD_REQUEST] = {"description": invalid}
    return responses


@contextmanager
def _orchestrator_errors() -> Iterator[None]:
    """Maps the orchestrator's refusals to HTTP errors; their messages are readable."""
    try:
        yield
    except runs.RunNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, RUN_NOT_FOUND) from None
    except orchestrator.RunConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except orchestrator.InvalidRequestError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_run(body: RunCreate) -> Run:
    """Creates a run and starts it."""
    run = await asyncio.to_thread(runs.create_run, body)
    orchestrator.start_run(run.id)
    return run


@router.get("")
def list_runs() -> list[Run]:
    """Every run, newest first, for the run history."""
    return runs.list_runs()


@router.get("/{run_id}", responses=_NOT_FOUND)
def get_run(run_id: str) -> RunDetail:
    """The run with its current artifacts and tasks."""
    detail = runs.get_run_detail(run_id)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, RUN_NOT_FOUND)
    return detail


@router.post(
    "/{run_id}/approvals",
    responses=_request_errors(
        "The run is not waiting for this approval, or it has ended",
        "The edited spec or design has problems; the message lists them",
    ),
)
async def approve(run_id: str, approval: ApprovalRequest) -> Run:
    """Approves the open gate (spec, design or final), with the user's edit if they gave one."""
    with _orchestrator_errors():
        return await orchestrator.resolve_gate(run_id, approval)


@router.post(
    "/{run_id}/answers",
    responses=_request_errors(
        "The run is not waiting for answers to questions",
        "An answer is for a question that was not asked, or a question is answered twice",
    ),
)
async def answer(run_id: str, body: AnswersRequest) -> Run:
    """Answers the PM's clarifying questions."""
    with _orchestrator_errors():
        return await orchestrator.submit_answers(run_id, body)


@router.post("/{run_id}/cancel", responses=_request_errors("The run has already ended"))
async def cancel(run_id: str) -> Run:
    """Stops the run and returns it once it is recorded as cancelled."""
    with _orchestrator_errors():
        return await orchestrator.cancel_run(run_id)


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    """Clients send nothing; this only notices when they go away."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


async def _send_events(websocket: WebSocket, run_id: str, after_seq: int) -> None:
    async for event in stream_events(run_id, after_seq):
        await websocket.send_text(event.model_dump_json())


@router.websocket("/{run_id}/events")
async def run_events(
    websocket: WebSocket, run_id: str, after_seq: Annotated[int, Query(ge=0)] = 0
) -> None:
    """Sends the run's events after `after_seq` as JSON `Event` messages: stored ones first,
    then live ones. Closes normally once the run's final event has been sent.
    """
    await websocket.accept()
    if await asyncio.to_thread(runs.get_run, run_id) is None:
        await websocket.close(code=WS_RUN_NOT_FOUND, reason=RUN_NOT_FOUND)
        return

    sender = asyncio.create_task(_send_events(websocket, run_id, after_seq))
    watcher = asyncio.create_task(_wait_for_disconnect(websocket))
    try:
        await asyncio.wait({sender, watcher}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (sender, watcher):
            task.cancel()
        await asyncio.gather(sender, watcher, return_exceptions=True)

    if watcher.done() and not watcher.cancelled():
        return  # the client left
    error = sender.exception()
    if isinstance(error, WebSocketDisconnect):
        return  # the client left while an event was being sent
    if error is not None:
        raise error
    await websocket.close()
