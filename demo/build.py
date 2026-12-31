"""Publish only the dashboard and a validated forecast. Keep local state private."""

import argparse
import json
import math
from datetime import date, timedelta
from pathlib import Path

REPO = "https://github.com/AdwaiT-ctrl/gridpeak"


def build(source: Path, output: Path) -> None:
    report = json.loads(source.read_bytes())
    # Freshness changes at London midnight, even if the next scheduled run fails.
    report.pop("fresh", None)
    history = report["history"]
    end = date.fromisoformat(report["evaluation"]["test_end"])
    target = date.fromisoformat(report["forecast"]["target_day"])
    cutoff = date.fromisoformat(report["quality"]["last_day"])
    if target - cutoff != timedelta(days=report["quality"]["horizon_days"]):
        raise ValueError("Inconsistent forecast horizon")
    if [r["day"] for r in history] != [str(end - timedelta(days=i)) for i in reversed(range(90))]:
        raise ValueError("Expected 90 consecutive test dates")
    for row in history:
        if not all(
            math.isfinite(row[k]) and row[k] > 0 for k in ("weekly_mw", "actual_mw", "boosted_mw")
        ):
            raise ValueError("Invalid demand")
    data = json.dumps(report, allow_nan=False, separators=(",", ":"))
    html = Path("src/gridpeak/index.html").read_text()
    html = html.replace('href="/v1/report"', 'href="./report.json"')
    html = html.replace('href="/docs">API docs', f'href="{REPO}">Source code')
    html = html.replace('href="/health"', f'href="{REPO}/actions/workflows/pages.yml"')
    if 'href="/' in html or 'href="./report.json"' not in html:
        raise ValueError("Unexpected dashboard links")
    output.mkdir(parents=True, exist_ok=True)
    if any(p.name not in {"index.html", "report.json"} for p in output.iterdir()):
        raise ValueError("Use a dedicated output directory")
    (output / "index.html").write_text(html)
    (output / "report.json").write_text(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path("data/report.json"))
    parser.add_argument("--out", type=Path, default=Path("dist"))
    args = parser.parse_args()
    build(args.report, args.out)
