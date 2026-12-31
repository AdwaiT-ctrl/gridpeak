import json
from datetime import date

import duckdb
import pytest
from pydantic import ValidationError

from gridpeak.bronze import digest, encode
from gridpeak.warehouse import Period, build, expected_periods, parse_day

END = date(2025, 12, 31)


def test_settlement_calendar():
    assert parse_day("01-Jan-23") == date(2023, 1, 1)
    assert expected_periods(date(2025, 3, 30)) == 46
    assert expected_periods(date(2025, 10, 26)) == 50
    assert expected_periods(END) == 48


@pytest.mark.parametrize(
    "field", [{"ND": "30000"}, {"ND": None}, {"unexpected": 1}, {"SETTLEMENT_PERIOD": 51}]
)
def test_strict_schema(recorded, field):
    row = json.loads(recorded)["result"]["records"][0]
    with pytest.raises(ValidationError):
        Period.model_validate(row | field)


def test_rollback_and_lags(capture, recorded):
    data = json.loads(recorded)
    records = data["result"]["records"]
    with duckdb.connect() as db:
        quality = build(db, capture(), END)
        assert quality["silver_rows"] == 17520 and quality["gold_labels"] == 336
        row = db.execute(
            "SELECT target_day,latest_peak,lag_7,mean_7 FROM gold WHERE peak_mw IS NULL"
        ).fetchone()
        peaks = [
            max(x["ND"] for x in records if x["SETTLEMENT_DATE"] == f"2025-12-{day}")
            for day in range(25, 32)
        ]
        assert row[:3] == (date(2026, 1, 2), peaks[-1], peaks[1])
        assert row[3] == pytest.approx(sum(peaks) / 7)
        records[0]["SETTLEMENT_PERIOD"] = 2
        with pytest.raises(duckdb.ConstraintException):
            build(db, capture(encode(data)), END)
        assert db.execute("SELECT count(*) FROM silver").fetchone()[0] == 17520
        records.pop(0)
        data["result"]["total"] -= 1
        with pytest.raises(ValueError, match="period coverage"):
            build(db, capture(encode(data)), END)


def test_rolling_forecasts_excluded_and_annual_wins(capture, recorded):
    manifest = capture()
    files = json.loads(manifest.read_bytes())["files"]
    raw = json.loads(recorded)
    records = raw["result"]["records"]
    raw["result"].update(
        records=[
            records[0] | {"FORECAST_ACTUAL_INDICATOR": "A", "ND": 99999},
            records[1] | {"FORECAST_ACTUAL_INDICATOR": "F", "ND": 0},
        ],
        total=2,
    )
    update = encode(raw)
    (manifest.parent / (digest(update) + ".json")).write_bytes(update)
    files.append(files[0] | {"source": "rolling", "sha256": digest(update), "rows": 2})
    revised = manifest.parent / ("manifest-" + digest(encode(files)) + ".json")
    revised.write_bytes(encode({"files": files}))
    with duckdb.connect() as db:
        assert build(db, revised, END)["overlaps"] == 1
        assert db.execute("SELECT max(demand_mw) FROM silver").fetchone()[0] < 99999
