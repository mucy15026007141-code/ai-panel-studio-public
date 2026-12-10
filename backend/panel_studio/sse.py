import asyncio
import json
import re
import time
from collections.abc import AsyncIterator

from fastapi import Request

from .errors import InvalidCursor
from .execution_store import EventBatch, ExecutionStore

POLL_SECONDS = 0.5
HEARTBEAT_SECONDS = 10.0
STREAM_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


def select_cursor(last_event_id: str | None, after: str) -> int:
    selected = last_event_id or after
    if not re.fullmatch(r"[0-9]+", selected):
        raise InvalidCursor
    digits = selected.lstrip("0")
    if len(digits) > 19:
        raise InvalidCursor
    return int(digits or "0")


def _encode(event: dict) -> str:
    data = {key: event[key] for key in ("discussion_id", "event_id", "created_at", "payload")}
    return f"id: {event['event_id']}\nevent: {event['type']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream_events(
    request: Request, store: ExecutionStore, room: str, after: int, batch: EventBatch,
) -> AsyncIterator[str]:
    last_send = time.monotonic()
    while not await request.is_disconnected():
        for event in batch.events:
            after = event["event_id"]
            yield _encode(event)
            last_send = time.monotonic()
        if batch.terminal and after == batch.last_event_id:
            return
        if time.monotonic() - last_send >= HEARTBEAT_SECONDS:
            yield ": heartbeat\n\n"
            last_send = time.monotonic()
        await asyncio.sleep(POLL_SECONDS)
        if await request.is_disconnected():
            return
        batch = await asyncio.to_thread(store.read_event_batch, room, after)
