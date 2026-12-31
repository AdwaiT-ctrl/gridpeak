# GridPeak architecture

Forecast the maximum half-hourly national demand (MW) for a Great Britain settlement day. Use a full intervening day between the last input and the target, so no part of the target day or the previous day enters the feature vector.

```mermaid
flowchart LR
    A[NESO CKAN API] --> B[Bronze JSON snapshots]
    B --> C{Strict contracts}
    C -->|valid| D[Silver settlement periods]
    D --> E[Gold calendar and lag features]
    E --> F[Rolling backtest and model fit]
    F --> G[MLflow SQLite]
    F --> H[Atomic forecast report]
    H --> I[FastAPI]
    J[Local scheduler] --> A
    C -->|invalid| K[Reject run and retain prior report]
```

## Ownership and boundaries

- `src/gridpeak/` contains the Python worker, API client, data contracts, models and HTTP routes.
- `src/gridpeak/sql/` contains the DuckDB transformations.
- `tests/` holds offline contract, integration and API tests.
- `data/` is runtime state. Only the worker writes here. The API reads a published JSON snapshot so it never competes for a database writer lock.
- `.github/workflows/` runs deterministic checks on changes.

The worker discovers annual datasets dynamically. It records raw API responses before validating observations. A single writer, explicit quality gates and atomic report replacement keep failed refreshes from exposing partial forecasts.

## Source contract

[Historic Demand Data](https://www.neso.energy/data-portal/historic-demand-data) provides settlement date, period index and ND in megawatts via CKAN. A normal local day contains 48 periods. The spring and autumn clock changes produce 46 and 50. The prediction target is the maximum ND value.

Supported by National Energy SO Open Data. [NESO Open Data Licence](https://www.neso.energy/data-portal/neso-open-licence).

## Recovery and tradeoffs

- One worker owns the file lock. Concurrent refreshes fail immediately. The API reads only the last published report and computes freshness against the London calendar on every request.
- The warehouse rebuild runs in a DuckDB transaction. A validation failure rolls it back. If training or tracking fails after commit, the warehouse can be newer than the published report. Compare the snapshot in the lineage table with the report before joining them. Retry the refresh after resolving the error.
- Each successful MLflow run has a matching report in `runs/<run_id>.json` after publication. Keep the corresponding Bronze manifest and its raw files together for replay. A new replay directory isolates historical evaluations from the serving path.
- The worker downloads the selected columns again to catch revisions. It deduplicates identical bytes by hash on disk. This favours simple replay and a bounded annual query over incremental updates. The annual response cap is 20,000 rows. Truncation fails the run.
- The non-root containers share a named volume. The API mount is read-only. Docker health checks measure availability of a report, while `fresh` tells clients whether it targets tomorrow. Check worker logs if the first run times out or freshness remains false.

## Interface design

The dashboard design follows [Unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
