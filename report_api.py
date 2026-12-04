"""Local read-only API for the latest paper-session report."""

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response

app = FastAPI(title="India Night Trader Paper API")
DEFAULT_REPORT = Path(__file__).resolve().parent / "output" / "report.json"


@app.get("/api/report")
def get_report() -> Response:
    report_path = Path(os.environ.get("NIGHT_TRADER_REPORT", DEFAULT_REPORT))
    try:
        report = report_path.read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503, detail="No paper report available yet. Run a replay or paper session."
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=503, detail="Paper report is temporarily unavailable.") from exc
    return Response(report, media_type="application/json", headers={"Cache-Control": "no-store"})
