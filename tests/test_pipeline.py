import asyncio
import json
import sqlite3
from datetime import date

import duckdb
import httpx
import pytest
from filelock import FileLock, Timeout

from gridpeak.api import app
from gridpeak.pipeline import latest_complete, refresh

END = date(2025, 12, 31)


def get(path):
    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            return await c.get(path)

    return asyncio.run(request())


def test_service_without_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIDPEAK_DATA", str(tmp_path))
    assert get("/health").status_code == 503
    assert get("/v1/forecast").status_code == 503
    assert get("/v1/report?days=91").status_code == 422
    assert get("/").status_code == 200


def test_pipeline_and_publication(capture, monkeypatch, tmp_path):
    monkeypatch.setenv("GRIDPEAK_DATA", str(tmp_path))
    manifest = capture()
    result = refresh(tmp_path, END, manifest)
    assert result == refresh(tmp_path, END, manifest)
    assert latest_complete(manifest, date(2026, 1, 1)) == END
    assert latest_complete(manifest, date(2026, 1, 2)) == END
    assert result["forecast"]["target_day"] == "2026-01-02"
    ev = result["evaluation"]
    assert ev["train_end"] == "2025-10-01" and ev["test_start"] == "2025-10-03"
    assert len(result["history"]) == 90
    assert len(ev["validation"]["trials"]) == 4
    for name in ("weekly", "boosted"):
        mae = sum(abs(x[name + "_mw"] - x["actual_mw"]) for x in result["history"]) / 90
        assert mae == pytest.approx(ev["metrics"][name]["mae_mw"], abs=0.005)
    with sqlite3.connect(tmp_path / "mlflow.db") as tracking:
        assert (
            tracking.execute("SELECT count(*) FROM runs WHERE status='FINISHED'").fetchone()[0] == 1
        )
        assert tracking.execute("SELECT value FROM metrics WHERE key='boosted_mae_mw'").fetchone()[
            0
        ] == pytest.approx(ev["metrics"]["boosted"]["mae_mw"])
    assert get("/health").json()["ready"]
    assert get("/v1/forecast").json()["run_id"] == result["run_id"]
    assert len(get("/v1/report?days=7").json()["history"]) == 7
    raw = json.loads(manifest.read_bytes())["files"][0]["sha256"]
    (manifest.parent / (raw + ".json")).write_bytes(b"broken")
    with pytest.raises(ValueError, match="Corrupt"):
        refresh(tmp_path, END, manifest)
    assert get("/v1/forecast").json()["run_id"] == result["run_id"]
    with duckdb.connect(str(tmp_path / "grid.duckdb")) as db:
        assert db.execute("SELECT count(*) FROM daily").fetchone()[0] == 365


def test_no_concurrent_writers(tmp_path):
    with FileLock(tmp_path / "pipeline.lock"), pytest.raises(Timeout):
        refresh(tmp_path)


def test_replay_requires_cutoff(tmp_path):
    with pytest.raises(ValueError, match="cutoff"):
        refresh(tmp_path, manifest=tmp_path / "missing")


def test_delayed_source_keeps_tomorrows_target(capture, tmp_path):
    report = refresh(tmp_path, END, capture(), horizon=3)
    assert report["forecast"]["target_day"] == "2026-01-03"
    assert report["evaluation"]["train_end"] == "2025-09-30"
    assert report["quality"]["horizon_days"] == 3
    with duckdb.connect(str(tmp_path / "grid.duckdb")) as db:
        mismatch = db.execute("""
            SELECT count(*) FROM gold g
            LEFT JOIN daily d ON d.day = g.target_day - 3
            WHERE g.latest_peak IS DISTINCT FROM d.peak_mw
            OR g.mean_28 IS DISTINCT FROM (
                SELECT avg(peak_mw) FROM daily
                WHERE day BETWEEN g.target_day - 30 AND g.target_day - 3
            )
        """).fetchone()
        assert mismatch == (0,)


def test_reject_live_horizon_override(tmp_path):
    with pytest.raises(ValueError, match="horizon"):
        refresh(tmp_path, horizon=3)
