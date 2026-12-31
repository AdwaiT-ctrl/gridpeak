"""GridPeak pipeline CLI."""

import argparse
import json
import logging
import os
from datetime import date
from pathlib import Path

os.environ.setdefault("MLFLOW_ENABLE_TELEMETRY", "false")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")


def main():
    from .pipeline import refresh, schedule

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(os.getenv("GRIDPEAK_DATA", "data")))
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Refresh or replay once")
    run.add_argument(
        "--through", type=date.fromisoformat, help="Last observation date (YYYY-MM-DD)"
    )
    run.add_argument("--horizon", type=int, choices=[2, 3], help="Days after --through (default 2)")
    run.add_argument("--manifest", type=Path, help="Replay cached responses with --through")
    run.add_argument("--force", action="store_true", help="Re-evaluate an unchanged snapshot")
    commands.add_parser("schedule", help="Run immediately and on each new settlement day")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.command == "schedule":
        schedule(args.data)
    else:
        report = refresh(
            args.data, args.through, args.manifest, force=args.force, horizon=args.horizon
        )
        print(json.dumps({k: v for k, v in report.items() if k != "history"}, indent=2))


if __name__ == "__main__":
    main()
