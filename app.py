"""TrialMatch web app.

Run locally:  uv run app.py   then open http://localhost:8000
Cloud Run:    uvicorn app:app --host 0.0.0.0 --port $PORT   (see Procfile)

Endpoints (both stream Server-Sent Events: progress, then one "done" event with the Screening):
  POST /match   {profile}                 round 1
  POST /refine  {state, answers}          round 2+: state is the Screening from the last "done" event
  GET  /health

The server keeps no patient data: the page holds the Screening and sends it back with answers.
"""

import asyncio
import json
import os
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from trialmatch import pipeline
from trialmatch.pipeline import Answer, Screening

KEEPALIVE_S = 15
HERE = Path(__file__).parent

app = FastAPI(title="TrialMatch")


class MatchRequest(BaseModel):
    profile: str = Field(max_length=pipeline.MAX_PROFILE_CHARS * 2)


class RefineRequest(BaseModel):
    state: Screening
    answers: list[Answer] = Field(max_length=10)


@app.get("/")
def index():
    # no-cache: a returning visitor always gets the current page, not one cached before a deploy
    return FileResponse(HERE / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/sample")
def sample():
    """A saved screening of the synthetic diabetes example, for the page's "See a sample screening"
    button: shows the full experience without any model calls (and is the demo's backup)."""
    return FileResponse(HERE / "data" / "sample_screening.json", media_type="application/json")


@app.get("/health")
def health():
    return {"status": "ok"}


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


def _stream(run) -> StreamingResponse:
    """Run `run(on_event)` in the background and stream its events, then the result."""
    queue: asyncio.Queue = asyncio.Queue()

    async def work():
        try:
            screening = await run(queue.put_nowait)
            queue.put_nowait({"type": "done", "screening": screening.model_dump()})
        except Exception as e:  # noqa: BLE001 -- auth, quota, a model that is down: show it, not a 500
            queue.put_nowait({"type": "error", "message": f"{type(e).__name__}: {str(e)[:300]}"})
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(work())

    async def events():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if event is None:
                    break
                yield _sse(event)
        finally:
            if not task.done():   # the page went away: stop spending model calls
                task.cancel()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/match")
async def match(req: MatchRequest):
    return _stream(lambda on_event: pipeline.match(req.profile, on_event=on_event))


@app.post("/refine")
async def refine(req: RefineRequest):
    return _stream(lambda on_event: pipeline.refine(req.state, req.answers, on_event=on_event))


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
