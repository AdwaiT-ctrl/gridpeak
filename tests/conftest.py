import gzip
import json
import os
from pathlib import Path

import httpx
import pytest

from gridpeak.bronze import ingest

os.environ["MLFLOW_ENABLE_TELEMETRY"] = "false"
os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"


@pytest.fixture(scope="session")
def recorded():
    return gzip.decompress((Path(__file__).parent / "fixtures" / "neso-2025.json.gz").read_bytes())


@pytest.fixture
def capture(tmp_path, recorded):
    def download(payload=recorded):
        key = json.loads(payload)["result"]["resource_id"]

        def route(request):
            if request.url.path.endswith("package_show"):
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "result": {
                            "resources": [
                                {
                                    "id": key,
                                    "name": "Historic Demand Data 2025",
                                    "datastore_active": True,
                                }
                            ]
                        },
                    },
                )
            assert request.url.path.endswith("datastore_search")
            assert request.url.params["resource_id"] == key
            return httpx.Response(200, content=payload)

        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            return ingest(tmp_path, range(2025, 2026), client)

    return download
