import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# --- Configuration (variables d'environnement) ---
VERSION = os.getenv("APP_VERSION", "dev")
TARGETS = [
    u.strip()
    for u in os.getenv("MONITORED_URLS", "https://example.com").split(",")
    if u.strip()
]
INTERVAL = int(os.getenv("CHECK_INTERVAL", "30"))
TIMEOUT = float(os.getenv("CHECK_TIMEOUT", "5"))

# --- Logs structurés ---
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format='{"time":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}',
)
log = logging.getLogger("app")

# --- Métriques Prometheus ---
REQUESTS = Counter("http_requests_total", "Requêtes HTTP", ["method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Latence HTTP", ["path"])
TARGET_UP = Gauge("target_up", "1 si la cible répond, 0 sinon", ["url"])
TARGET_LATENCY = Gauge(
    "target_latency_seconds", "Latence de la dernière vérification", ["url"]
)

# --- État en mémoire ---
results: dict[str, dict] = {}


async def check(client: httpx.AsyncClient, url: str) -> None:
    """Vérifie une URL et met à jour l'état et les métriques."""
    start = time.perf_counter()
    try:
        r = await client.get(url, timeout=TIMEOUT, follow_redirects=True)
        up, code = r.status_code < 400, r.status_code
    except httpx.HTTPError:
        up, code = False, None
    latency = time.perf_counter() - start

    prev = results.get(url, {"checks": 0, "successes": 0})
    checks = prev["checks"] + 1
    successes = prev["successes"] + (1 if up else 0)
    results[url] = {
        "url": url,
        "up": up,
        "status_code": code,
        "latency_ms": round(latency * 1000),
        "checks": checks,
        "successes": successes,
        "availability_pct": round(100 * successes / checks, 2),
    }
    TARGET_UP.labels(url).set(1 if up else 0)
    TARGET_LATENCY.labels(url).set(latency)
    log.info(
        "check url=%s up=%s code=%s latency_ms=%s",
        url, up, code, round(latency * 1000),
    )


async def monitor_loop() -> None:
    async with httpx.AsyncClient() as client:
        while True:
            await asyncio.gather(*(check(client, u) for u in TARGETS))
            await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(monitor_loop())
    yield
    task.cancel()


app = FastAPI(title="Uptime Monitor", lifespan=lifespan)


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    LATENCY.labels(request.url.path).observe(time.perf_counter() - start)
    REQUESTS.labels(request.method, request.url.path, response.status_code).inc()
    return response


@app.get("/health")
def health():
    return {"status": "ok", "version": VERSION}


@app.get("/status")
def status():
    targets = list(results.values())
    if not targets:
        overall = "unknown"
    elif all(t["up"] for t in targets):
        overall = "up"
    else:
        overall = "degraded"
    return {"overall": overall, "targets": targets}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)