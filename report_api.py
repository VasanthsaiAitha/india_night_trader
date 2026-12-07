"""Local API for paper report reads and optional watcher controls."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response

from paper_session import PaperSession, SessionConflict

ROOT = Path(__file__).resolve().parent
DEFAULT_REPORT = ROOT / "output" / "report.json"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@asynccontextmanager
async def lifespan(app):
    values = [os.environ.get(f"NIGHT_TRADER_SESSION_{name}") for name in ("CONFIG", "FEED", "OUTPUT")]
    if any(values) and not all(values):
        raise ValueError("Set all three NIGHT_TRADER_SESSION paths to enable paper controls.")
    app.state.paper_session = PaperSession(*(Path(value).resolve() for value in values)) if all(values) else None
    try:
        yield
    finally:
        if app.state.paper_session is not None:
            await asyncio.to_thread(app.state.paper_session.close)


app = FastAPI(title="India Night Trader Paper API", lifespan=lifespan)


@app.get("/api/report")
def get_report(request: Request) -> Response:
    session = getattr(request.app.state, "paper_session", None)
    report_path = session.report if session else Path(os.environ.get("NIGHT_TRADER_REPORT", DEFAULT_REPORT))
    try:
        report = report_path.read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503, detail="No paper report available yet. Run a replay or paper session."
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=503, detail="Paper report is temporarily unavailable.") from exc
    return Response(report, media_type="application/json", headers={"Cache-Control": "no-store"})


@app.get("/api/session")
def session_status(request: Request):
    session = getattr(request.app.state, "paper_session", None)
    if session is None:
        return {"enabled": False, "state": "idle", "paused": False, "error": None}
    return session.status()


@app.post("/api/session/{action}")
def session_action(action: Literal["start", "pause", "resume", "stop"], request: Request):
    origin = request.headers.get("origin")
    if (request.client is None or request.client.host not in LOCAL_HOSTS
            or request.url.hostname not in LOCAL_HOSTS
            or request.headers.get("x-paper-control") != "1"
            or (origin and urlsplit(origin).hostname not in LOCAL_HOSTS)):
        raise HTTPException(status_code=403, detail="Paper session controls are local only.")
    session = getattr(request.app.state, "paper_session", None)
    if session is None:
        raise HTTPException(status_code=409, detail="Paper session controls are disabled.")
    try:
        if action == "start":
            return session.start()
        if action == "stop":
            return session.stop()
        return session.set_paused(action == "pause")
    except SessionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="Check the local paper config and session paths.") from exc
