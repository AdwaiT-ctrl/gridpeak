# GridPeak

**[Open the live demo](https://adwait-ctrl.github.io/gridpeak/)** · Explore 90 days of electricity demand and compare both forecasts. No sign-in or installation required.

[![CI](https://github.com/AdwaiT-ctrl/gridpeak/actions/workflows/ci.yml/badge.svg)](https://github.com/AdwaiT-ctrl/gridpeak/actions/workflows/ci.yml)

**How high will electricity demand climb in Great Britain tomorrow?** GridPeak forecasts the largest half-hourly national demand reading of the day. It accounts for late data, tests each model against a weekly baseline and publishes a forecast with its observation cutoff and error history.

On a 90-day test ending 31 December 2025, gradient boosting reduced mean absolute error by **23.2%** compared with using the same weekday a week earlier. The model was closer on **52 of 90 days**.

![Daily peaks in MW plotted against boosted forecasts on the 90 held-out days](docs/backtest.svg)

## Explore the forecast

Select **14 days** for a closer look, then move across the chart or use the arrow keys to inspect a day. The daily predictions change with the selected date. The error metrics cover all 90 test days.

The [publishing workflow](https://github.com/AdwaiT-ctrl/gridpeak/actions/workflows/pages.yml) runs daily at 05:27 UTC. It fetches NESO observations, trains and evaluates the models, then publishes the validated report and dashboard to GitHub Pages. If a run fails, the previous report stays visible. The dashboard checks the target date against the London calendar and labels older forecasts as historical.

## Run locally

Install Docker Engine with Compose v2 or later. The first run needs internet access for the image, packages and NESO API. No API key, cloud account or GPU is required.

```bash
git clone https://github.com/AdwaiT-ctrl/gridpeak.git
cd gridpeak
make up
```

With Docker alone, run `docker compose up --build -d --wait --wait-timeout 600`. Open the [dashboard](http://127.0.0.1:8000/) or [API explorer](http://127.0.0.1:8000/docs). Set `GRIDPEAK_PORT=8010 make up` to use a different host port.

- Home and End jump to the first and last dates. Expand **Daily values in MW** to find the highlighted row.
- `curl -fsS http://127.0.0.1:8000/v1/forecast` returns the prediction, both candidates, the cutoff, the run ID and a freshness flag.
- `curl -fsS 'http://127.0.0.1:8000/v1/report?days=7'` returns the last seven comparisons plus validation scores, model settings, data checks and lineage.
- `make logs` shows the ingestion and training logs. `make refresh` runs a check on demand. `make down` stops the services and retains the named volume.

## How it works

```mermaid
flowchart LR
    S[Local scheduler] --> A[NESO public API]
    A --> B[Bronze · JSON and SHA-256 manifests]
    B --> V{Pydantic and calendar checks}
    V -->|pass| D[Silver · DuckDB half-hours]
    D --> G[Gold · SQL features and daily peaks]
    G --> M[Time-series validation and refit]
    M --> L[MLflow · SQLite]
    L --> R[Atomic JSON report]
    R --> F[FastAPI and interactive chart]
    V -->|fail| K[Retain previous report]
```

| Layer | Engineering choice |
| --- | --- |
| Bronze | Python 3.12 and HTTPX discover annual and rolling resources. Bounded retries cover transient failures. Response totals and resource IDs guard against truncated or misdirected downloads. |
| Silver | Strict Pydantic contracts reject malformed observations. DuckDB excludes forecast rows, resolves overlapping actuals in favour of annual records and checks every local day for 46, 48 or 50 settlement periods. |
| Gold | SQL derives daily peaks, recent values, rolling statistics, weekly lags and calendar features. The last feature row has no label and represents tomorrow. |
| Model | scikit-learn compares a seven-day lag with histogram gradient boosting. MLflow records model choice, data and code identifiers, trial losses, parameters and test metrics locally. |
| Serving | A single writer publishes a complete report by atomic replacement. FastAPI reads a read-only volume and listens on the host loopback interface. |

### Handling late data

At forecast time, today's peak is unknown. If yesterday is complete, the newest permissible observation for target day **T** is **T−2**. When yesterday is incomplete, the worker switches the entire training and scoring pipeline to **T−3**. It also increases the gap between training and validation from one to two days. Missing periods earlier in the series reject the refresh.

The worker runs on startup, then at 00:15 London time. It checks hourly while yesterday is incomplete and retries failed runs after 15 minutes. An unchanged snapshot, cutoff, horizon and code revision reuse the published run. Before first publication, the API returns HTTP 503 for data requests. After a failure, check `fresh` on [/health](http://127.0.0.1:8000/health) to distinguish a dated forecast from tomorrow's.

## Backtest and interpretation

The [reference run](docs/backtest.json) used [three annual API snapshots](docs/sources.json) covering 2023–2025. The warehouse validated **52,608 half-hours**, including six clock changes, and produced **1,067 labelled examples** after the feature warm-up. The test covers 3 October through 31 December 2025 with a two-day observation lag.

| Model | Validation MAE | Test MAE | Test RMSE | Test bias |
| --- | ---: | ---: | ---: | ---: |
| Same weekday last week | 1,305 MW | 1,949 MW | 2,572 MW | −347 MW |
| Gradient boosting | 816 MW | **1,496 MW** | **1,986 MW** | +116 MW |

Bias is prediction minus actual. Three expanding validation folds of 28 days each selected 15 leaves and L2 regularization of 1 from four candidates. Validation MAE also determines whether to serve the baseline or the boosted model. The test model was fitted through 1 October and held fixed while lagged observations advanced each day. A separate fit on all available labels produced the following historical forecast.

```json
{
  "target_day": "2026-01-02",
  "model": "boosted",
  "peak_mw": 39831.04,
  "weekly_mw": 33010,
  "boosted_mw": 39831.04
}
```

**Where it failed.** On Christmas Day the model predicted 36,925 MW against 30,422 MW observed. The features capture weekly and seasonal patterns but have no explicit holiday or weather inputs. The reference run uses revised historical observations and simulates a fixed publication delay. It cannot reconstruct every data revision available on each original forecast date. Live scores move with the window and data lag.

## Reproduce and inspect

For native development, install Python 3.12, Make and uv 0.14.0. The lockfile pins dependencies. The tests use a compressed copy of the 2025 API response and run offline once dependencies are installed.

```bash
make setup
make check
export PYTHONPATH=src
uv run --locked python -m gridpeak --data data/reference run --through 2025-12-31
uv run --locked python -m gridpeak --data data/replay run --through 2025-12-31 \
  --manifest data/reference/bronze/manifest-*.json
```

Use a fresh reference directory for the wildcard. If the provider revises a resource, choose the exact manifest named in the run report. Pass `--horizon 3` to replay a delayed run. Add `--force` to log a new evaluation for unchanged inputs.

```bash
uv run --locked python - <<'PY'
from pathlib import Path
import mlflow
db = Path("data/reference/mlflow.db").resolve()
client = mlflow.MlflowClient(tracking_uri=f"sqlite:///{db}")
experiment = client.get_experiment_by_name("gridpeak")
for run in client.search_runs([experiment.experiment_id]):
    print(run.info.run_id, run.data.params["selected"], run.data.metrics)
PY
```

For native live operation, run `make run` followed by `make serve` with the Compose stack stopped. The default native state is in `data/`. Compose keeps its own state in `/state`. See the [architecture and recovery notes](docs/architecture.md) for storage and failure boundaries.

## Data and attribution

Supported by National Energy SO Open Data. The worker reads the ND field from [Historic Demand Data](https://www.neso.energy/data-portal/historic-demand-data) and actual observations from the [Daily Demand Update](https://www.neso.energy/data-portal/daily-demand-update/demand_data_update). Data, including the recorded test fixture, is covered by the [NESO Open Data Licence](https://www.neso.energy/data-portal/neso-open-licence).
