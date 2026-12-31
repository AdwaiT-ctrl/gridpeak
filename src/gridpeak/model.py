"""Rolling validation with an availability embargo and an untouched evaluation window."""

from pathlib import Path

import duckdb
import mlflow
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import ParameterGrid, TimeSeriesSplit
from threadpoolctl import threadpool_limits

TEST_DAYS = 90
SEED = 42
GRID = {"max_leaf_nodes": [7, 15], "l2_regularization": [1.0, 10.0]}
FEATURES = [
    "latest_peak",
    "previous_peak",
    "lag_7",
    "lag_14",
    "lag_28",
    "mean_7",
    "std_7",
    "mean_28",
    "weekday",
    "weekend",
    "annual_sin",
    "annual_cos",
]


def scores(y, pred) -> dict[str, float]:
    residual = pred - y
    return {
        "mae_mw": float(np.mean(np.abs(residual))),
        "rmse_mw": float(np.sqrt(np.mean(residual**2))),
        "bias_mw": float(np.mean(residual)),
    }


def fit(params, x, y):
    # Disable sklearn's random internal validation split for ordered samples.
    return HistGradientBoostingRegressor(
        **params, max_iter=120, learning_rate=0.06, early_stopping=False, random_state=SEED
    ).fit(x, y)


def evaluate(db: duckdb.DuckDBPyConnection) -> dict:
    rows = db.execute(
        f"SELECT target_day,peak_mw,{','.join(FEATURES)} FROM gold ORDER BY target_day"
    ).fetchall()
    if len(rows) < 250 or rows[-1][1] is not None:
        raise ValueError("Need at least 249 labeled days followed by one forecast row")
    x = np.asarray([r[2:] for r in rows], dtype=np.float64)
    y = np.asarray([r[1] for r in rows[:-1]], dtype=np.float64)
    if not np.isfinite(x).all() or not np.isfinite(y).all() or (y <= 0).any():
        raise ValueError("Invalid model inputs")
    # Do not train on labels still unpublished at the first prediction origin.
    horizon = (rows[-1][0] - rows[-2][0]).days
    if horizon not in (2, 3):
        raise ValueError("Invalid forecast horizon")
    gap = horizon - 1
    split = len(y) - TEST_DAYS
    dev = slice(0, split - gap)
    test = slice(split, len(y))
    splits = list(TimeSeriesSplit(n_splits=3, test_size=28, gap=gap).split(x[dev]))
    weekly = x[:, FEATURES.index("lag_7")]
    weekly_cv = [scores(y[v], weekly[v])["mae_mw"] for _, v in splits]
    candidates = []
    with threadpool_limits(limits=1):
        for params in ParameterGrid(GRID):
            losses = []
            for train, val in splits:
                model = fit(params, x[train], y[train])
                losses.append(scores(y[val], model.predict(x[val]))["mae_mw"])
            candidates.append(
                {"params": params, "fold_mae": losses, "mae_mw": float(np.mean(losses))}
            )
        best = min(candidates, key=lambda trial: trial["mae_mw"])
        selected = "boosted" if best["mae_mw"] < np.mean(weekly_cv) else "weekly"
        fitted = fit(best["params"], x[dev], y[dev])
        predicted = fitted.predict(x[test])
        refit = fit(best["params"], x[:-1], y)
        next_peak = float(refit.predict(x[-1:])[0])
    metrics = {"weekly": scores(y[test], weekly[test]), "boosted": scores(y[test], predicted)}
    history = [
        {
            "day": str(rows[i][0]),
            "actual_mw": int(y[i]),
            "weekly_mw": int(weekly[i]),
            "boosted_mw": round(float(p), 2),
        }
        for i, p in enumerate(predicted, start=split)
    ]
    return {
        "forecast": {
            "target_day": str(rows[-1][0]),
            "model": selected,
            "peak_mw": round(next_peak if selected == "boosted" else float(weekly[-1]), 2),
            "weekly_mw": int(weekly[-1]),
            "boosted_mw": round(next_peak, 2),
        },
        "evaluation": {
            "train_end": str(rows[split - horizon][0]),
            "test_start": history[0]["day"],
            "test_end": history[-1]["day"],
            "test_days": TEST_DAYS,
            "metrics": metrics,
            "validation": {
                "weekly_mae_mw": float(np.mean(weekly_cv)),
                "best": best,
                "trials": candidates,
            },
        },
        "history": history,
    }


def track(root: Path, report: dict) -> str:
    root = root.resolve()
    mlflow.set_tracking_uri(f"sqlite:///{root / 'mlflow.db'}")
    mlflow.set_experiment("gridpeak")
    evaluation = report["evaluation"]
    with mlflow.start_run(run_name=report["forecast"]["target_day"]) as run:
        mlflow.log_params(
            {
                "seed": SEED,
                "horizon_days": report["quality"]["horizon_days"],
                "features": ",".join(FEATURES),
                "snapshot": report["snapshot"],
                "revision": report["revision"],
                "observed_through": report["quality"]["last_day"],
                "test_start": evaluation["test_start"],
                "train_end": evaluation["train_end"],
                "selected": report["forecast"]["model"],
                **evaluation["validation"]["best"]["params"],
            }
        )
        for name, values in evaluation["metrics"].items():
            mlflow.log_metrics({f"{name}_{k}": v for k, v in values.items()})
        mlflow.log_metrics(
            {
                "validation_weekly_mae_mw": evaluation["validation"]["weekly_mae_mw"],
                "validation_boosted_mae_mw": evaluation["validation"]["best"]["mae_mw"],
            }
        )
        for i, trial in enumerate(evaluation["validation"]["trials"]):
            mlflow.log_metric("trial_mae_mw", trial["mae_mw"], step=i)
        return run.info.run_id
