"""TrialMatch web app.

Run locally:  uv run app.py   then open http://localhost:8000
Cloud Run:    uvicorn app:app --host 0.0.0.0 --port $PORT
"""

import os
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse

app = FastAPI(title="TrialMatch")


@app.get("/")
def index():
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
