"""PAPER reports, watch controls and settings."""

import asyncio
import os
from pathlib import Path
from typing import Literal
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from fastapi.responses import JSONResponse
from backend.execution.paper.session import SessionConflict
from fastapi import APIRouter
from backend.api.dependencies import require_local_control
from backend.api.dependencies import require_dashboard
from backend.api.dependencies import dashboard_json
from backend.api.dependencies import dashboard_result
from backend.api.configuration import DEFAULT_REPORT


router = APIRouter()


def paper_controller(app):
    configured = getattr(app.state, "paper_session", None)
    dashboard = getattr(app.state, "dashboard_paper", None)
    return configured or (dashboard.controller if dashboard else None)


@router.get("/api/standalone-paper")
def standalone_paper():
    from backend.reporting.standalone import snapshot

    folder = os.environ.get("NIGHT_TRADER_STANDALONE_DIR")
    if not folder:
        raise HTTPException(503, "Standalone PAPER directory is not configured.")
    root = Path(folder)
    metadata = Path(os.environ.get("NIGHT_TRADER_STANDALONE_METADATA", root / "session-metadata.json"))
    try:
        return JSONResponse(snapshot(root, metadata), headers={"Cache-Control": "no-store"})
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        raise HTTPException(503, "Standalone PAPER snapshot unavailable.") from None


@router.get("/api/report")
def get_report(request: Request) -> Response:
    session = paper_controller(request.app)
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


@router.get("/api/session")
def session_status(request: Request):
    session = paper_controller(request.app)
    if session is None:
        return {"enabled": False, "state": "idle", "paused": False, "error": None}
    return session.status()


@router.post("/api/session/{action}")
def session_action(action: Literal["start", "pause", "resume", "stop"], request: Request):
    require_local_control(request)
    try:
        session = getattr(request.app.state, "paper_session", None)
        if session is None:
            dashboard = getattr(request.app.state, "dashboard_paper", None)
            if dashboard is None:
                raise SessionConflict("Paper session controls are disabled.")
            return dashboard.action(action)
        if action == "start":
            return session.start()
        if action == "stop":
            return session.stop()
        return session.set_paused(action == "pause")
    except SessionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="Check the local paper config and session paths.") from exc


@router.get("/api/dashboard/paper")
def dashboard_paper_settings(request: Request):
    require_dashboard(request)
    return JSONResponse({"config": request.app.state.dashboard_paper.config}, headers={"Cache-Control": "no-store"})


@router.post("/api/dashboard/paper")
async def save_dashboard_paper(request: Request):
    require_dashboard(request)
    if request.app.state.paper_session is not None:
        raise HTTPException(status_code=409, detail="The backend is already managing an externally configured paper session.")
    payload = await dashboard_json(request, limit=65536)
    return await asyncio.to_thread(dashboard_result, request.app.state.dashboard_paper.save, payload)
