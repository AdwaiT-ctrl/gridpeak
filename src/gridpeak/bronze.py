"""Discover annual NESO resources and persist exact, content-addressed JSON."""

import hashlib
import json
import logging
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx

BASE = "https://api.neso.energy/api/3/action/"
LOG = logging.getLogger(__name__)
LIMIT = 20_000  # Even a leap year has only 17,568 settlement periods.


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staging = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            staging.unlink(missing_ok=True)
            raise
    try:
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False, indent=2).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(client: httpx.Client, action: str, **params: str | int) -> bytes:
    for attempt in range(4):
        delay = 2**attempt
        try:
            response = client.get(BASE + action, params=params)
            response.raise_for_status()
            return response.content
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if attempt == 3 or (status not in (408, 429) and status < 500):
                raise
            retry_after = exc.response.headers.get("Retry-After", "")
            if retry_after.isdecimal():
                delay = min(60, max(delay, int(retry_after)))
        except httpx.TransportError:
            if attempt == 3:
                raise
        LOG.warning("retrying %s in %ds after attempt %d", action, delay, attempt + 1)
        time.sleep(delay)
    raise RuntimeError("Retry budget exhausted")


def result(payload: bytes) -> dict:
    parsed = json.loads(payload)
    if parsed.get("success") is not True or not isinstance(parsed.get("result"), dict):
        raise ValueError("Unexpected CKAN response")
    return parsed["result"]


def resource_id(catalog: dict, name: str) -> str:
    matches = [
        r
        for r in catalog["resources"]
        if r.get("name") == name and r.get("datastore_active") is True
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected one active resource for {name}")
    return str(UUID(matches[0]["id"]))


def ingest(root: Path, years: range, client: httpx.Client, *, live: bool = False) -> Path:
    if not years:
        raise ValueError("No years requested")
    catalog = result(fetch(client, "package_show", id="historic-demand-data"))
    folder = root / "bronze"
    files = []
    sources = {}
    for year in years:
        name = f"Historic Demand Data {year}"
        # Early in January the rolling feed may be the only source for the new year.
        if (
            live
            and year == years[-1]
            and not any(r.get("name") == name for r in catalog["resources"])
        ):
            continue
        sources[str(year)] = resource_id(catalog, name)
    if live:
        rolling = result(fetch(client, "package_show", id="daily-demand-update"))
        sources["rolling"] = resource_id(rolling, "Demand Data Update")
    for source, resource in sources.items():
        fields = "_id,SETTLEMENT_DATE,SETTLEMENT_PERIOD,ND"
        if source == "rolling":
            fields += ",FORECAST_ACTUAL_INDICATOR"
        payload = fetch(
            client,
            "datastore_search",
            resource_id=resource,
            fields=fields,
            limit=LIMIT,
            sort="_id asc",
        )
        sha = digest(payload)
        path = folder / f"{sha}.json"
        if not path.exists() or digest(path.read_bytes()) != sha:
            atomic_write(path, payload)
        table = result(payload)
        count = len(table["records"])
        if not 0 < count <= LIMIT or table["total"] != count or table["resource_id"] != resource:
            raise ValueError(f"Incomplete or misdirected response for {source}: {count} rows")
        LOG.info("bronze source=%s rows=%s sha256=%s", source, count, sha)
        files.append({"source": source, "resource": resource, "sha256": sha, "rows": count})
    key = digest(encode(files))
    manifest = folder / f"manifest-{key}.json"
    if not manifest.exists():
        atomic_write(
            manifest, encode({"files": files, "captured_at": datetime.now(UTC).isoformat()})
        )
    return manifest
