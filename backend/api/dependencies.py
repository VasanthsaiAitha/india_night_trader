"""Loopback access checks and dashboard request handling."""

import json
import sqlite3
from urllib.parse import urlsplit
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from backend.brokers.kotak.client import LiveCheckError
from backend.brokers.kotak.quotes import QuoteCheckError
from backend.execution.paper.session import SessionConflict


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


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
