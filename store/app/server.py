"""Haystack photo store node (store1 / store2).

Internal API (called only by photo_access):
  PUT    /needles/{photo_id}/{size}   body = encoded image bytes -> 201
  GET    /needles/{photo_id}/{size}   -> 200 bytes | 404
  DELETE /needles/{photo_id}          -> 204 (tombstones every size, idempotent)
  POST   /admin/compact               -> 200 compaction result
  GET    /stats, /healthz, /livez, /metrics
"""

import json
import logging
import os
import re
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.concurrency import run_in_threadpool

from . import metrics
from .volume import CorruptNeedle, NeedleStore


STORE_ID = os.getenv("STORE_ID", "store")
DATA_DIR = os.getenv("DATA_DIR", "/data")
MAX_VOLUME_BYTES = int(os.getenv("MAX_VOLUME_BYTES", str(64 * 1024 * 1024)))
MAX_NEEDLE_BYTES = int(os.getenv("MAX_NEEDLE_BYTES", str(16 * 1024 * 1024)))
FSYNC = os.getenv("FSYNC", "true").lower() == "true"
SIZES = [s for s in os.getenv("SIZES", "full,thumb").split(",") if s]

COMPACT_INTERVAL_SECONDS = float(os.getenv("COMPACT_INTERVAL_SECONDS", "60"))
COMPACT_DEAD_RATIO = float(os.getenv("COMPACT_DEAD_RATIO", "0.5"))
COMPACT_MIN_DEAD_BYTES = int(os.getenv("COMPACT_MIN_DEAD_BYTES", str(1024 * 1024)))

PHOTO_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
SIZE_RE = re.compile(r"^[a-z0-9_]{1,16}$")


logger = logging.getLogger("haystack.store")
logger.setLevel(logging.INFO)
logger.propagate = False

if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)

# "haystack.store.volume" propagates to the "haystack.store" handler above.


store = NeedleStore(DATA_DIR, MAX_VOLUME_BYTES, fsync=FSYNC)


def _auto_compactor(stop: threading.Event) -> None:
    """Compact when dead bytes dominate the volumes."""
    while not stop.wait(COMPACT_INTERVAL_SECONDS):
        try:
            stats = store.stats()
            total = stats["live_bytes"] + stats["dead_bytes"]

            if (
                total
                and stats["dead_bytes"] >= COMPACT_MIN_DEAD_BYTES
                and stats["dead_bytes"] / total >= COMPACT_DEAD_RATIO
            ):
                store.compact()

        except Exception:
            logger.exception("automatic compaction failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Rebuild the needle index before accepting traffic, so /healthz is
    # only reachable once the store can serve reads.
    await run_in_threadpool(store.load)

    stop = threading.Event()
    compactor = threading.Thread(target=_auto_compactor, args=(stop,), daemon=True)
    compactor.start()

    try:
        yield
    finally:
        stop.set()
        store.close()


app = FastAPI(
    title="Haystack Store",
    description=f"Append-only photo store node {STORE_ID}",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_logging(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid4().hex
    start = time.perf_counter()
    status_code = 500

    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response

    finally:
        if request.url.path not in ("/livez", "/metrics"):
            logger.info(json.dumps({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "service": STORE_ID,
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 3),
            }))


def _key(photo_id: str, size: str) -> str:
    if not PHOTO_ID_RE.match(photo_id):
        raise HTTPException(status_code=400, detail="invalid photo id")

    if not SIZE_RE.match(size):
        raise HTTPException(status_code=400, detail="invalid size")

    return f"{photo_id}/{size}"


@app.put("/needles/{photo_id}/{size}", status_code=201)
async def put_needle(photo_id: str, size: str, request: Request):
    key = _key(photo_id, size)
    data = await request.body()

    if not data:
        raise HTTPException(status_code=400, detail="empty body")

    if len(data) > MAX_NEEDLE_BYTES:
        raise HTTPException(status_code=413, detail="needle too large")

    await run_in_threadpool(store.write, key, data)

    return {"store": STORE_ID, "key": key, "bytes": len(data)}


@app.get("/needles/{photo_id}/{size}")
def get_needle(photo_id: str, size: str):
    key = _key(photo_id, size)
    metrics.LOOKUPS.inc()

    start = time.perf_counter()

    try:
        data = store.read(key)
    except CorruptNeedle as exc:
        logger.error(json.dumps({"service": STORE_ID, "error": str(exc)}))
        # 500 makes photo_access fall back to the other replica.
        raise HTTPException(status_code=500, detail="corrupt needle") from exc

    if data is None:
        raise HTTPException(status_code=404, detail="needle not found")

    metrics.READS.inc()
    metrics.READ_LATENCY.observe(time.perf_counter() - start)

    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"X-Store-Id": STORE_ID, "X-Disk-Ops": "1"},
    )


@app.delete("/needles/{photo_id}", status_code=204)
def delete_photo(photo_id: str):
    for size in SIZES:
        store.delete(_key(photo_id, size))

    return Response(status_code=204)


@app.post("/admin/compact")
def compact():
    return store.compact()


@app.get("/stats")
def stats():
    return {"store": STORE_ID, **store.stats()}


@app.get("/healthz")
def health_check():
    return {"status": "healthy", "service": STORE_ID, "needles": len(store.index)}


@app.get("/livez")
def live_check():
    return {"status": "alive"}


@app.get("/metrics")
def metrics_endpoint():
    metrics.refresh(store.stats())
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
