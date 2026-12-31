"""Strict API contracts and transactional DuckDB transformations."""

import json
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import duckdb
from pydantic import BaseModel, ConfigDict, Field

from .bronze import digest, encode, result

LONDON = ZoneInfo("Europe/London")
SQL = Path(__file__).with_name("sql")


class Period(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    row_id: int = Field(alias="_id", gt=0)
    day: str = Field(alias="SETTLEMENT_DATE")
    period: int = Field(alias="SETTLEMENT_PERIOD", ge=1, le=50)
    mw: int = Field(alias="ND", ge=0, le=100_000)


class Update(Period):
    indicator: Literal["A", "F"] = Field(alias="FORECAST_ACTUAL_INDICATOR")


@lru_cache(maxsize=4096)
def parse_day(raw: str) -> date:
    # NESO switched to ISO dates after the 2023 partition.
    for pattern in ("%Y-%m-%d", "%d-%b-%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise ValueError(f"Unsupported settlement date {raw!r}")


def expected_periods(day: date) -> int:
    start = datetime.combine(day, time.min, tzinfo=LONDON)
    end = start + timedelta(days=1)
    return int((end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() / 1800)


def stage(db, spec: dict, folder: Path, through: date) -> None:
    source = spec["source"]
    raw = (folder / (spec["sha256"] + ".json")).read_bytes()
    if digest(raw) != spec["sha256"]:
        raise ValueError(f"Corrupt Bronze file for {source}")
    response = result(raw)
    records = response["records"]
    if len(records) != spec["rows"] or response["resource_id"] != spec["resource"]:
        raise ValueError("Manifest does not match response")
    rows = []
    schema = Update if source == "rolling" else Period
    for record in records:
        obs = schema.model_validate(record)
        day = parse_day(obs.day)
        if isinstance(obs, Update):
            if obs.indicator == "F":
                continue
        elif day.year != int(source):
            raise ValueError(f"Unexpected year for {day}")
        if day <= through:
            if obs.mw == 0:
                raise ValueError(f"Zero actual demand on {day}")
            rows.append((day, obs.period, obs.mw))
    if rows:
        days, periods, values = zip(*rows, strict=True)
        db.execute(
            "INSERT INTO incoming SELECT ?, unnest(?::DATE[]), unnest(?::INTEGER[]), unnest(?::INTEGER[])",
            [source, days, periods, values],
        )


def verify_manifest(manifest: Path) -> list[dict]:
    files = json.loads(manifest.read_bytes())["files"]
    if manifest.stem != "manifest-" + digest(encode(files)):
        raise ValueError("Manifest integrity failure")
    for spec in files:
        sha = spec["sha256"]
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("Invalid snapshot digest")
        if digest((manifest.parent / f"{sha}.json").read_bytes()) != sha:
            raise ValueError(f"Corrupt Bronze file for {spec['source']}")
    return files


def build(db: duckdb.DuckDBPyConnection, manifest: Path, through: date, horizon: int = 2) -> dict:
    if horizon not in (2, 3):
        raise ValueError("Expected a two- or three-day observation lag")
    files = verify_manifest(manifest)
    start = date(int(files[0]["source"]), 1, 1)
    db.execute("BEGIN")
    try:
        db.execute("""CREATE OR REPLACE TEMP TABLE incoming (
            source VARCHAR, day DATE, period SMALLINT, demand_mw INTEGER,
            PRIMARY KEY (source,day,period))""")
        for spec in files:
            stage(db, spec, manifest.parent, through)
        db.execute((SQL / "silver.sql").read_text())
        days = db.execute(
            "SELECT day, periods, first_period, last_period FROM daily ORDER BY day"
        ).fetchall()
        if (
            len(days) != (through - start).days + 1
            or not days
            or days[0][0] != start
            or days[-1][0] != through
        ):
            raise ValueError(
                f"Missing days, expected uninterrupted coverage from {start} to {through}"
            )
        for day, n, low, high in days:
            if low != 1 or high != n or n != expected_periods(day):
                raise ValueError(f"Invalid period coverage on {day}: {n} periods")
        if len(days) < 30:
            raise ValueError("At least 30 complete days needed")
        db.execute((SQL / "gold.sql").read_text(), {"horizon": horizon})
        n_gold, labels, latest = db.execute(
            "SELECT count(*),count(peak_mw),max(target_day) FROM gold"
        ).fetchone()
        if (
            n_gold != len(days) - horizon - 26
            or labels != n_gold - 1
            or latest != through + timedelta(days=horizon)
        ):
            raise ValueError("Gold target alignment failed")
        n_raw = db.execute("SELECT count(*) FROM incoming").fetchone()[0]
        n_silver = sum(r[1] for r in days)
        quality = {
            "horizon_days": horizon,
            "first_day": str(start),
            "last_day": str(through),
            "daily_rows": len(days),
            "silver_rows": n_silver,
            "gold_labels": labels,
            "overlaps": n_raw - n_silver,
            "clock_change_days": sum(n != 48 for _, n, _, _ in days),
        }
        db.execute(
            "CREATE OR REPLACE TABLE lineage AS SELECT ? AS snapshot, ?::DATE AS through_day",
            [manifest.stem, through],
        )
        db.execute("DROP TABLE incoming")
        db.execute("COMMIT")
        return quality
    except BaseException:
        db.execute("ROLLBACK")
        raise
