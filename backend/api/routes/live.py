"""Supervised execution controls and broker session routes."""

import asyncio
from datetime import datetime
import backend.api.orders as dashboard_orders
from backend.execution.live.recovery import reconcile_exit
from backend.accounting.charges import reconcile_cnc
from backend.accounting.charges import reconcile_mis
from backend.accounting.charges import record_statement_charges
import re
import sqlite3
from typing import Literal
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import JSONResponse
from backend.brokers.kotak.client import LiveCheckError
from backend.brokers.kotak.session import session_process_alive
from backend.core.market_time import IST
from backend.risk.policy import mis_risk
from fastapi import APIRouter
from backend.api.dependencies import LOCAL_HOSTS, require_local_control
from backend.api.dependencies import require_dashboard
from backend.api.dependencies import dashboard_json
from backend.api.dependencies import dashboard_result
from backend.api.configuration import live_journal


router = APIRouter()


@router.get("/api/dashboard/kotak")
def dashboard_kotak_status(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.status)


@router.get("/api/dashboard/kotak/trading-date")
def dashboard_kotak_trading_date(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.get_trading_date)


@router.get("/api/dashboard/kotak/mis-policy")
def dashboard_kotak_mis_policy(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.get_mis_policy)


@router.post("/api/dashboard/kotak/{action}")
async def dashboard_kotak_action(action: Literal["signin", "refresh", "disconnect", "budget", "quote", "cash-evidence", "trading-date", "mis-policy"], request: Request):
    require_dashboard(request)
    service = request.app.state.dashboard_kotak
    if action == "cash-evidence":
        payload = await dashboard_json(request, limit=256)
        return await asyncio.to_thread(dashboard_result, service.record_cash_evidence, payload)
    if action == "quote":
        return await asyncio.to_thread(dashboard_result, service.quote)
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
    if action == "trading-date":
        if request.method == "GET":
            return await asyncio.to_thread(dashboard_result, service.get_trading_date)
        payload = await dashboard_json(request, limit=128)
        date_str = payload.get("date")
        if not isinstance(date_str, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date_str):
            raise HTTPException(status_code=422, detail="Enter a trading date in YYYY-MM-DD format.")
        return await asyncio.to_thread(dashboard_result, service.set_trading_date, date_str)
    if action == "mis-policy":
        if request.method == "GET":
            return await asyncio.to_thread(dashboard_result, service.get_mis_policy)
        payload = await dashboard_json(request, limit=256)
        return await asyncio.to_thread(dashboard_result, service.set_mis_policy, payload)
    if action == "disconnect":
        await asyncio.to_thread(service.close)
        return dashboard_result(service.status)
    return await asyncio.to_thread(dashboard_result, service.refresh)


@router.post("/api/dashboard/statements")
async def reconcile_statements(request: Request):
    require_dashboard(request)
    data = await dashboard_json(request, limit=768)
    fields = {"product", "trade_date", "buy_fill", "sell_fill", "buy_note", "sell_note", "ledger_extra", "ledger_net"}
    if set(data) != fields or not all(isinstance(value, str) for value in data.values()):
        raise HTTPException(status_code=422, detail="Provide both fill IDs and all statement amounts.")
    try:
        await asyncio.to_thread(record_statement_charges, request.app.state.dashboard_kotak.journal, **data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Journal unavailable. Check recorded charges before retrying.") from None
    return {"message": "Matched the statement amounts to the recorded fills."}


@router.post("/api/dashboard/orders/{action}")
async def dashboard_order(action: Literal["preview", "confirm"], request: Request):
    require_dashboard(request)
    payload = await dashboard_json(request, limit=512)
    operation = dashboard_orders.preview if action == "preview" else dashboard_orders.confirm
    return await asyncio.to_thread(dashboard_result, operation, request.app.state.dashboard_kotak, payload)


def recover_mis_exit(service):
    with service._lock:
        engine = dashboard_orders.execution(service, "MIS")
        service._session.require_reconciled_session()
        service.review = None
        return reconcile_exit(engine)


@router.post("/api/dashboard/mis-recovery")
async def dashboard_mis_recovery(request: Request):
    require_dashboard(request)
    return await asyncio.to_thread(dashboard_result, recover_mis_exit, request.app.state.dashboard_kotak)


@router.get("/api/live-test")
def live_test_status(request: Request):
    if (request.client is None or request.client.host not in LOCAL_HOSTS
            or request.url.hostname not in LOCAL_HOSTS):
        raise HTTPException(status_code=403, detail="Live test journal is local only.")
    try:
        journal = live_journal()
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
        result["inventory"] = reconcile_cnc(result)
        result["mis_results"] = reconcile_mis(result)
        risk = mis_risk(result, datetime.now(IST))
        service = getattr(request.app.state, "dashboard_kotak", None)
        connected = service is not None and service._session is not None and session["state"] == "ACTIVE"
        result["writes_enabled"] = dashboard_orders.writes_enabled() and connected
        result["sync_failed"] = bool(getattr(service, "sync_failed", False))
        if risk["level"] != "clear" and (broker_attention or result["sync_failed"] or not connected):
            risk = dict(risk, level="urgent", message="MIS sync unavailable. Check Kotak and resolve exposure now.")
        result["mis_risk"] = risk
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Live test journal temporarily unavailable.")


@router.post("/api/live-test/halt")
def live_test_halt(request: Request):
    require_local_control(request, header="x-live-test-control")
    try:
        live_journal().halt()
        return {"halted": True}
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Unable to latch emergency stop. Stop the local terminal and check Kotak.")


@router.post("/api/live-test/orders/{order_id}/request-cancel")
def live_test_request_cancel(order_id: str, request: Request):
    require_local_control(request, header="x-live-test-control")
    try:
        live_journal().request_cancel(order_id)
        return {"requested": True}
    except LiveCheckError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Unable to record cancellation request. Check Kotak manually.")


@router.post("/api/dashboard/mis-margin")
async def mis_margin(request: Request):
    require_dashboard(request)
    from backend.risk.margin_preview import preview
    payload = await dashboard_json(request, limit=256)
    if not isinstance(payload, dict):
        raise HTTPException(422, "Expected symbol and budget.")
    try:
        result = await asyncio.to_thread(preview, request.app.state.dashboard_kotak, payload)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except LiveCheckError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:
        raise HTTPException(503, f"Read-only margin unavailable: {type(exc).__name__}. Refresh and retry.") from None
