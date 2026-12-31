"""Serve only complete published snapshots. No model or warehouse writes."""

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

app = FastAPI(
    title="GridPeak",
    version="1.0.0",
    description="Great Britain peak demand in MW. Supported by National Energy SO Open Data.",
)


def report() -> dict:
    path = Path(os.getenv("GRIDPEAK_DATA", "data")) / "report.json"
    try:
        current = json.loads(path.read_bytes())
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "No complete forecast available") from exc
    today = datetime.now(ZoneInfo("Europe/London")).date()
    current["fresh"] = date.fromisoformat(current["forecast"]["target_day"]) == today + timedelta(
        days=1
    )
    return current


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/health")
def health():
    current = report()
    return {"ready": True, "fresh": current["fresh"], "generated_at": current["generated_at"]}


@app.get("/v1/forecast")
def forecast():
    current = report()
    return {
        **current["forecast"],
        "fresh": current["fresh"],
        "horizon_days": current["quality"]["horizon_days"],
        "observed_through": current["quality"]["last_day"],
        "run_id": current["run_id"],
        "generated_at": current["generated_at"],
    }


@app.get("/v1/report")
def details(days: int = Query(90, ge=1, le=90)):
    current = report()
    current["history"] = current["history"][-days:]
    return current
