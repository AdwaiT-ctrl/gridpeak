"""Single-writer refreshes with bounded ingestion, reproducible replay and atomic publication."""

import json
import logging
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import httpx
from filelock import FileLock

from .bronze import atomic_write, digest, encode, ingest, result
from .model import evaluate, track
from .warehouse import LONDON, build, expected_periods, parse_day, verify_manifest

LOG = logging.getLogger(__name__)


def latest_complete(manifest: Path, today: date) -> date:
    """Permit a one-day delay, but never silently skip a hole inside the series."""
    yesterday = today - timedelta(days=1)
    available = set()
    for spec in json.loads(manifest.read_bytes())["files"]:
        if spec["source"] not in (str(yesterday.year), "rolling"):
            continue
        records = result((manifest.parent / (spec["sha256"] + ".json")).read_bytes())["records"]
        available.update(
            r["SETTLEMENT_PERIOD"]
            for r in records
            if r.get("FORECAST_ACTUAL_INDICATOR", "A") == "A"
            and parse_day(r["SETTLEMENT_DATE"]) == yesterday
        )
    if available == set(range(1, expected_periods(yesterday) + 1)):
        return yesterday
    LOG.warning("Yesterday is incomplete. Using a three-day observation lag.")
    return yesterday - timedelta(days=1)


def revision() -> str:
    folder = Path(__file__).parent
    sources = sorted(folder.glob("*.py")) + sorted((folder / "sql").glob("*.sql"))
    return digest(b"".join(p.read_bytes() for p in sources))


def refresh(
    root: Path,
    through: date | None = None,
    manifest: Path | None = None,
    *,
    force: bool = False,
    horizon: int | None = None,
) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    today = datetime.now(LONDON).date()
    if through is not None and through >= today:
        raise ValueError("The cutoff must be a completed GB settlement day")
    if horizon is not None and (through is None or horizon not in (2, 3)):
        raise ValueError("Specify --through with a horizon of 2 or 3")
    if manifest and not through:
        raise ValueError("Offline replay requires an explicit cutoff")
    with FileLock(root / "pipeline.lock", timeout=0):
        if manifest is None:
            years = (
                range(through.year - 2, through.year + 1)
                if through
                else range(today.year - 3, today.year + 1)
            )
            with httpx.Client(timeout=httpx.Timeout(45, connect=10)) as client:
                manifest = ingest(root, years, client, live=through is None)
        cutoff = through or latest_complete(manifest, today)
        horizon = (horizon or 2) if through else (today - cutoff).days + 1
        revision_id = revision()
        report_path = root / "report.json"
        if (
            not force
            and report_path.exists()
            and (root / "grid.duckdb").exists()
            and (root / "mlflow.db").exists()
        ):
            try:
                previous = json.loads(report_path.read_bytes())
            except json.JSONDecodeError:
                LOG.warning("Replacing unreadable report")
                previous = {}
            if (
                previous.get("snapshot"),
                previous.get("revision"),
                previous.get("quality", {}).get("last_day"),
                previous.get("quality", {}).get("horizon_days"),
            ) == (
                manifest.stem,
                revision_id,
                str(cutoff),
                horizon,
            ):
                verify_manifest(manifest)
                LOG.info("Snapshot already evaluated, retaining run %s", previous["run_id"])
                return previous
        with duckdb.connect(
            str(root / "grid.duckdb"), config={"threads": 2, "memory_limit": "384MB"}
        ) as db:
            quality = build(db, manifest, cutoff, horizon)
            LOG.info("quality=%s", quality)
            report = dict(
                evaluate(db),
                quality=quality,
                snapshot=manifest.stem,
                revision=revision_id,
                generated_at=datetime.now(UTC).isoformat(),
                attribution="Supported by National Energy SO Open Data",
            )
        report["run_id"] = track(root, report)
        payload = encode(report)
        atomic_write(root / "runs" / (report["run_id"] + ".json"), payload)
        atomic_write(report_path, payload)
        LOG.info("Published run %s for %s", report["run_id"], report["forecast"]["target_day"])
        return report


def schedule(root: Path) -> None:
    while True:
        try:
            report = refresh(root)
            now = datetime.now(LONDON)
            if report["quality"]["last_day"] == str(now.date() - timedelta(days=1)):
                # Check shortly after midnight local time, including on clock changes.
                midnight = (now + timedelta(days=1)).replace(
                    hour=0, minute=15, second=0, microsecond=0
                )
                delay = max(60, midnight.timestamp() - now.timestamp())
            else:
                delay = 3600
        except Exception:
            LOG.exception("Refresh failed. Keeping previous publication.")
            delay = 900
        LOG.info("Next attempt in %.0f seconds", delay)
        time.sleep(delay)
