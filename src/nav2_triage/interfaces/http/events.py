"""SSE replay over the committed event journal. No transaction spans a client wait."""

import asyncio
from collections.abc import AsyncIterator
from time import monotonic

from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.jobs import Progress, Runtime


async def subscribe(
    runtime: Runtime, request: Request, run_id: str, after: int, last_id: str | None
) -> Response:
    if last_id is not None:
        if not last_id.isascii() or not last_id.isdecimal() or len(last_id) > 12:
            raise InputError("invalid_cursor", "Read the run snapshot again")
        after = int(last_id)
    initial = await asyncio.to_thread(runtime.queue.events, run_id, after)
    if initial == ((), "terminal"):
        return Response(status_code=204)

    async def stream() -> AsyncIterator[str]:
        cursor = after
        page = initial
        heartbeat = monotonic()
        while runtime.ready and not await request.is_disconnected():
            items, state = page
            for event in items:
                data = Progress(run_id=run_id, event=event).model_dump_json()
                yield f"id: {event.seq}\nevent: progress\ndata: {data}\n\n"
                cursor = event.seq
            if state == "terminal":
                return
            if state == "interrupted":
                yield "event: interrupted\ndata: {}\n\n"
                return
            if not items:
                if monotonic() - heartbeat >= 10:
                    yield ": heartbeat\n\n"
                    heartbeat = monotonic()
                await asyncio.sleep(0.25)
            try:
                page = await asyncio.to_thread(runtime.queue.events, run_id, cursor)
            except (InputError, StoreError, ValueError):
                yield "event: resync\ndata: {}\n\n"
                return

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
