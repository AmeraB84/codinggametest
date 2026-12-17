import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app, check, results

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_state():
    results.clear()


def run_check(url: str, status_code: int):
    transport = httpx.MockTransport(lambda req: httpx.Response(status_code))

    async def run():
        async with httpx.AsyncClient(transport=transport) as c:
            await check(c, url)

    asyncio.run(run())


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_status_unknown_when_empty():
    assert client.get("/status").json()["overall"] == "unknown"


def test_check_up():
    run_check("https://ok.test", 200)
    assert results["https://ok.test"]["up"] is True
    assert client.get("/status").json()["overall"] == "up"


def test_check_down():
    run_check("https://ko.test", 503)
    assert results["https://ko.test"]["up"] is False
    assert client.get("/status").json()["overall"] == "degraded"


def test_metrics_exposed():
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "http_requests_total" in r.text