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
