import json

import httpx
import pytest

from gridpeak.bronze import digest, fetch


def test_idempotent_capture(capture, recorded):
    first = capture()
    assert first == capture()
    assert len(list(first.parent.glob("*.json"))) == 2
    assert (first.parent / f"{digest(recorded)}.json").read_bytes() == recorded


def test_incomplete_response(capture, recorded):
    payload = json.loads(recorded)
    payload["result"]["records"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        capture(json.dumps(payload).encode())


@pytest.mark.parametrize(("code", "attempts"), [(429, 4), (503, 4), (404, 1)])
def test_retry_budget(monkeypatch, code, attempts):
    calls = []
    monkeypatch.setattr("gridpeak.bronze.time.sleep", lambda _: None)

    def fail(req):
        calls.append(req.url)
        return httpx.Response(code)

    with (
        httpx.Client(transport=httpx.MockTransport(fail)) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        fetch(client, "package_show")
    assert len(calls) == attempts


def test_transient_network_failure(monkeypatch):
    delays = []
    monkeypatch.setattr("gridpeak.bronze.time.sleep", delays.append)

    def retry(req):
        if not delays:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(retry)) as client:
        assert fetch(client, "datastore_search") == b"ok"
    assert delays == [1]
