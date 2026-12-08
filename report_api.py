"""Local API for paper report reads and optional watcher controls."""

import asyncio
import json
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from dashboard_backend import DashboardKotak, DashboardPaper
from kotak_live import LiveCheckError
from kotak_quote_check import QuoteCheckError
from kotak_session import session_process_alive
from live_execution import Journal
from paper_session import PaperSession, SessionConflict

ROOT = Path(__file__).resolve().parent
DEFAULT_REPORT = ROOT / "output" / "report.json"
CONTROL_ROOT = ROOT / "output" / "dashboard"
LIVE_POLICY = ROOT / "output" / "live-test" / "policy.json"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@asynccontextmanager
async def lifespan(app):
    values = [os.environ.get(f"NIGHT_TRADER_SESSION_{name}") for name in ("CONFIG", "FEED", "OUTPUT")]
    if any(values) and not all(values):
        raise ValueError("Set all three NIGHT_TRADER_SESSION paths to enable paper controls.")
    app.state.paper_session = PaperSession(*(Path(value).resolve() for value in values)) if all(values) else None
    app.state.dashboard_kotak = DashboardKotak(Journal(), LIVE_POLICY)
    app.state.dashboard_paper = DashboardPaper(CONTROL_ROOT, Journal(CONTROL_ROOT / "settings.sqlite3"),
                                              app.state.dashboard_kotak.paper_quotes)
    try:
        yield
    finally:
        if app.state.paper_session is not None:
            await asyncio.to_thread(app.state.paper_session.close)
        if app.state.dashboard_paper.controller is not None:
            await asyncio.to_thread(app.state.dashboard_paper.controller.close)
        await asyncio.to_thread(app.state.dashboard_kotak.close)


app = FastAPI(title="India Night Trader Paper API", lifespan=lifespan)


def paper_controller(app):
    configured = getattr(app.state, "paper_session", None)
    dashboard = getattr(app.state, "dashboard_paper", None)
    return configured or (dashboard.controller if dashboard else None)


@app.get("/api/report")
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


@app.get("/api/session")
def session_status(request: Request):
    session = paper_controller(request.app)
    if session is None:
        return {"enabled": False, "state": "idle", "paused": False, "error": None}
    return session.status()


@app.post("/api/session/{action}")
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


def require_local_control(request, *, header="x-paper-control"):
    origin = request.headers.get("origin")
    if (request.client is None or request.client.host not in LOCAL_HOSTS
            or request.url.hostname not in LOCAL_HOSTS
            or request.headers.get(header) != "1"
            or (origin and urlsplit(origin).hostname not in LOCAL_HOSTS)):
        raise HTTPException(status_code=403, detail="Session controls are local only.")


def require_dashboard(request):
    require_local_control(request, header="x-night-trader-dashboard")
    origin = request.headers.get("origin")
    if (request.method == "POST" and not origin) or (origin and
            (urlsplit(origin).netloc != request.url.netloc or urlsplit(origin).scheme != request.url.scheme)):
        raise HTTPException(status_code=403, detail="Use the dashboard from the same local origin.")


async def dashboard_json(request, *, limit):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise HTTPException(status_code=415, detail="Send a JSON request.")
    try:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > limit:
                raise HTTPException(status_code=413, detail="Dashboard request is too large.")
        payload = json.loads(body)
    except (UnicodeError, ValueError):
        raise HTTPException(status_code=422, detail="Invalid dashboard request.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid dashboard request.")
    return payload


def dashboard_result(call, *args):
    try:
        return JSONResponse(call(*args), headers={"Cache-Control": "no-store"})
    except (LiveCheckError, QuoteCheckError, SessionConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
        raise HTTPException(status_code=422, detail="The local session or settings could not be verified.") from None
    except Exception:
        raise HTTPException(status_code=503, detail="The broker request could not be completed.") from None


@app.get("/api/dashboard/paper")
def dashboard_paper_settings(request: Request):
    require_dashboard(request)
    return JSONResponse({"config": request.app.state.dashboard_paper.config}, headers={"Cache-Control": "no-store"})


@app.post("/api/dashboard/paper")
async def save_dashboard_paper(request: Request):
    require_dashboard(request)
    if request.app.state.paper_session is not None:
        raise HTTPException(status_code=409, detail="The backend is already managing an externally configured paper session.")
    payload = await dashboard_json(request, limit=65536)
    return await asyncio.to_thread(dashboard_result, request.app.state.dashboard_paper.save, payload)


@app.get("/api/dashboard/kotak")
def dashboard_kotak_status(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.status)


@app.post("/api/dashboard/kotak/{action}")
async def dashboard_kotak_action(action: Literal["signin", "refresh", "disconnect", "budget"], request: Request):
    require_dashboard(request)
    service = request.app.state.dashboard_kotak
    if action == "signin":
        payload = await dashboard_json(request, limit=128)
        totp = payload.get("totp")
        if not isinstance(totp, str) or not re.fullmatch(r"[0-9]{6}", totp):
            raise HTTPException(status_code=422, detail="Enter a six-digit authenticator code.")
        return await asyncio.to_thread(dashboard_result, service.sign_in, totp)
    if action == "budget":
        payload = await dashboard_json(request, limit=128)
        budget = payload.get("budget")
        if not isinstance(budget, str) or not re.fullmatch(r"[0-9]{1,7}(\.[0-9]{1,2})?", budget):
            raise HTTPException(status_code=422, detail="Enter a positive INR budget with up to two decimals.")
        return await asyncio.to_thread(dashboard_result, service.set_budget, budget)
    if action == "disconnect":
        await asyncio.to_thread(service.close)
        return dashboard_result(service.status)
    return await asyncio.to_thread(dashboard_result, service.refresh)


@app.get("/api/live-test")
def live_test_status(request: Request):
    if (request.client is None or request.client.host not in LOCAL_HOSTS
            or request.url.hostname not in LOCAL_HOSTS):
        raise HTTPException(status_code=403, detail="Live test journal is local only.")
    try:
        journal = Journal()
        result = journal.view()
        session = result.get("session") or {"state": "CLOSED"}
        if session["state"] in {"ACTIVE", "AUTHENTICATING"} and not session_process_alive(journal.session_lock_path):
            session["state"] = "CLOSED"
        test_quantity = sum(
            order["executed_quantity"] * (1 if order["side"] == "B" else -1)
            for order in result["orders"]
        )
        broker_attention = session["state"] != "ACTIVE" or bool(session.get("reconciliation_required"))
        session["positions_require_attention"] = broker_attention and (
            test_quantity > 0 or any(position["net_quantity"] for position in result["positions"])
            or any(order["state"] not in {"COMPLETE", "CANCELLED", "REJECTED"} for order in result["orders"])
        )
        result["session"] = session
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Live test journal temporarily unavailable.")


@app.post("/api/live-test/halt")
def live_test_halt(request: Request):
    require_local_control(request, header="x-live-test-control")
    try:
        Journal().halt()
        return {"halted": True}
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Unable to latch emergency stop. Stop the local terminal and check Kotak.")


@app.post("/api/live-test/orders/{order_id}/request-cancel")
def live_test_request_cancel(order_id: str, request: Request):
    require_local_control(request, header="x-live-test-control")
    try:
        Journal().request_cancel(order_id)
        return {"requested": True}
    except LiveCheckError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Unable to record cancellation request. Check Kotak manually.")
