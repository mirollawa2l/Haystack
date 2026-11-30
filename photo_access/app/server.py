"""photo_access: photo cache + replica coordination in front of store1/store2.

Internal API (called by the frontend gateway):
  PUT    /photos/{id}                       body = PNG -> 201 replica locations
  GET    /photos/{id}?size=full|thumb[&locations=store1,store2]
                                            -> 200 image/webp | 404 | 503
  DELETE /photos/{id}                       -> 204 (cache invalidated, stores tombstoned)
  POST   /admin/compact                     -> compaction result per store
  GET    /stores, /healthz, /livez, /metrics
"""

import asyncio
import json
import logging
import random
import re
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.concurrency import run_in_threadpool

from . import config
from .imaging import CONTENT_TYPE, InvalidImage, render_variants
from .metrics import (
    CACHE_HITS,
    CACHE_MISSES,
    DELETES,
    PHOTO_READS,
    READ_LATENCY,
    REPLICA_FAILURES,
    STORE_DISK_OPS,
    UPLOADS,
)
from .pending import PendingDeletes
from .photo_cache import PhotoCache


PHOTO_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

logger = logging.getLogger("haystack.photo_access")
logger.setLevel(logging.INFO)
logger.propagate = False

if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)


# ---------------------------------------------------------------- replicas

class Replicas:
    """Talks to the store nodes and remembers which ones recently failed."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.down_until: dict[str, float] = {}

    def mark_down(self, store: str, op: str) -> None:
        REPLICA_FAILURES.labels(store, op).inc()
        self.down_until[store] = time.monotonic() + config.STORE_DOWN_SECONDS

    def mark_up(self, store: str) -> None:
        self.down_until.pop(store, None)

    def read_order(self, candidates: list[str]) -> list[str]:
        """Healthy replicas first (shuffled to spread load), suspected ones last."""
        now = time.monotonic()
        healthy = [s for s in candidates if self.down_until.get(s, 0) <= now]
        suspect = [s for s in candidates if s not in healthy]
        random.shuffle(healthy)
        return healthy + suspect

    async def read(self, photo_id: str, size: str, candidates: list[str], request_id: str):
        saw_not_found = False

        for store in self.read_order(candidates):
            url = f"{config.STORES[store]}/needles/{photo_id}/{size}"

            try:
                response = await self.client.get(url, headers={"X-Request-ID": request_id})
            except httpx.HTTPError:
                self.mark_down(store, "read")
                continue

            if response.status_code == 200:
                self.mark_up(store)
                return response.content, store

            if response.status_code == 404:
                self.mark_up(store)
                saw_not_found = True
                continue

            self.mark_down(store, "read")

        if saw_not_found:
            raise HTTPException(status_code=404, detail="photo not found")

        raise HTTPException(status_code=503, detail="no store replica reachable")

    async def write(self, store: str, photo_id: str, variants: dict, request_id: str) -> bool:
        base = config.STORES[store]

        async def put(size: str, data: bytes) -> bool:
            response = await self.client.put(
                f"{base}/needles/{photo_id}/{size}",
                content=data,
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-Request-ID": request_id,
                },
            )
            return response.status_code in (200, 201)

        try:
            results = await asyncio.gather(
                *(put(size, v["data"]) for size, v in variants.items())
            )
        except httpx.HTTPError:
            self.mark_down(store, "write")
            return False

        if not all(results):
            self.mark_down(store, "write")
            return False

        self.mark_up(store)
        return True

    async def delete(self, store: str, photo_id: str, request_id: str) -> bool:
        try:
            response = await self.client.delete(
                f"{config.STORES[store]}/needles/{photo_id}",
                headers={"X-Request-ID": request_id},
            )
        except httpx.HTTPError:
            self.mark_down(store, "delete")
            return False

        if response.status_code in (200, 204, 404):
            self.mark_up(store)
            return True

        self.mark_down(store, "delete")
        return False

    async def get_json(self, store: str, method: str, path: str, timeout: float | None = None):
        try:
            response = await self.client.request(
                method,
                f"{config.STORES[store]}{path}",
                timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
            )
            if response.status_code == 200:
                return response.json()
        except (httpx.HTTPError, ValueError):
            pass
        return None


# ------------------------------------------------------------------ startup

async def _retry_pending(app: FastAPI) -> None:
    """Re-send deletes/invalidations that failed while a node was unreachable."""
    while True:
        await asyncio.sleep(config.DELETE_RETRY_SECONDS)

        try:
            for photo_id, targets in app.state.pending.snapshot().items():
                for target in targets:
                    if target == "cache":
                        ok = await app.state.cache.invalidate(photo_id)
                    elif target in config.STORES:
                        ok = await app.state.replicas.delete(target, photo_id, "pending-delete")
                    else:
                        ok = True

                    if ok:
                        app.state.pending.done(photo_id, target)

        except Exception:
            logger.exception("pending delete retry failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    timeout = httpx.Timeout(
        config.READ_TIMEOUT,
        connect=config.CONNECT_TIMEOUT,
        pool=config.CONNECT_TIMEOUT,
    )

    limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)

    async with httpx.AsyncClient(timeout=timeout, limits=limits, trust_env=False) as client:
        app.state.replicas = Replicas(client)
        app.state.cache = PhotoCache()
        app.state.pending = PendingDeletes(config.DATA_DIR)

        retry_task = asyncio.create_task(_retry_pending(app))

        try:
            yield
        finally:
            retry_task.cancel()
            await app.state.cache.close()


app = FastAPI(
    title="Haystack Photo Access",
    description="Photo cache and replica coordination for the Haystack stores",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_logging(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid4().hex
    request.state.request_id = request_id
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
                "service": "photo_access",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 3),
            }))


def _check_id(photo_id: str) -> None:
    if not PHOTO_ID_RE.match(photo_id):
        raise HTTPException(status_code=404, detail="photo not found")


def _candidates(locations: str | None) -> list[str]:
    if locations:
        named = [s.strip() for s in locations.split(",") if s.strip() in config.STORES]
        if named:
            return named
    return list(config.STORES)


# ------------------------------------------------------------------ upload

@app.put("/photos/{photo_id}", status_code=201)
async def upload_photo(photo_id: str, request: Request):
    if not PHOTO_ID_RE.match(photo_id):
        raise HTTPException(status_code=400, detail="invalid photo id")

    raw = await request.body()

    if not raw:
        raise HTTPException(status_code=400, detail="empty body")

    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="image too large")

    try:
        variants = await run_in_threadpool(render_variants, raw)
    except InvalidImage as exc:
        UPLOADS.labels("invalid").inc()
        raise HTTPException(status_code=400, detail="body is not a valid image") from exc

    replicas: Replicas = request.app.state.replicas
    request_id = request.state.request_id
    stores = list(config.STORES)

    results = await asyncio.gather(
        *(replicas.write(store, photo_id, variants, request_id) for store in stores)
    )

    written = [store for store, ok in zip(stores, results) if ok]
    failed = [store for store, ok in zip(stores, results) if not ok]

    if len(written) < config.MIN_WRITE_REPLICAS:
        # Do not leave orphan needles behind; unreachable ones go to the retry queue.
        cleanup = await asyncio.gather(
            *(replicas.delete(store, photo_id, request_id) for store in stores)
        )
        request.app.state.pending.add(
            photo_id, [store for store, ok in zip(stores, cleanup) if not ok]
        )

        UPLOADS.labels("failed").inc()
        raise HTTPException(
            status_code=503,
            detail=f"only {len(written)} of {config.MIN_WRITE_REPLICAS} required replicas written",
        )

    UPLOADS.labels("ok").inc()

    return {
        "photo_id": photo_id,
        "store_locations": written,
        "failed_locations": failed,
        "content_type": CONTENT_TYPE,
        "sizes": {
            size: {"bytes": len(v["data"]), "width": v["width"], "height": v["height"]}
            for size, v in variants.items()
        },
    }


# -------------------------------------------------------------------- read

@app.get("/photos/{photo_id}")
async def read_photo(
    photo_id: str,
    request: Request,
    size: str = Query("full"),
    locations: str | None = Query(None),
):
    if size not in config.SIZES:
        raise HTTPException(status_code=400, detail="size must be 'full' or 'thumb'")

    _check_id(photo_id)

    start = time.perf_counter()
    cache: PhotoCache = request.app.state.cache

    data = await cache.get(photo_id, size)

    if data is not None:
        CACHE_HITS.labels("photo").inc()
        PHOTO_READS.inc()
        READ_LATENCY.labels("cache").observe(time.perf_counter() - start)

        return Response(
            content=data,
            media_type=CONTENT_TYPE,
            headers={"X-Cache": "HIT"},
        )

    CACHE_MISSES.labels("photo").inc()

    data, store = await request.app.state.replicas.read(
        photo_id, size, _candidates(locations), request.state.request_id
    )

    STORE_DISK_OPS.inc()
    PHOTO_READS.inc()

    await cache.set(photo_id, size, data)

    READ_LATENCY.labels("store").observe(time.perf_counter() - start)

    return Response(
        content=data,
        media_type=CONTENT_TYPE,
        headers={"X-Cache": "MISS", "X-Served-By": store},
    )


# ------------------------------------------------------------------ delete

@app.delete("/photos/{photo_id}", status_code=204)
async def delete_photo(photo_id: str, request: Request):
    _check_id(photo_id)

    cache: PhotoCache = request.app.state.cache
    replicas: Replicas = request.app.state.replicas
    request_id = request.state.request_id
    stores = list(config.STORES)

    # 1. Drop cached bytes so no new hit can be served.
    await cache.invalidate(photo_id)

    # 2. Tombstone the needles on every replica (all of them, not only the
    #    recorded locations, so a stray copy cannot survive).
    results = await asyncio.gather(
        *(replicas.delete(store, photo_id, request_id) for store in stores)
    )

    # 3. Invalidate again: a read that raced with step 2 may have refilled it.
    cache_ok = await cache.invalidate(photo_id)

    unreachable = [store for store, ok in zip(stores, results) if not ok]

    if not cache_ok:
        unreachable.append("cache")

    request.app.state.pending.add(photo_id, unreachable)

    DELETES.inc()

    return Response(
        status_code=204,
        headers={"X-Pending-Targets": ",".join(unreachable)} if unreachable else None,
    )


# ------------------------------------------------------------------- admin

@app.post("/admin/compact")
async def compact_stores(request: Request):
    replicas: Replicas = request.app.state.replicas
    stores = list(config.STORES)

    results = await asyncio.gather(
        *(replicas.get_json(store, "POST", "/admin/compact", timeout=60.0) for store in stores)
    )

    return dict(zip(stores, results))


@app.get("/stores")
async def store_stats(request: Request):
    replicas: Replicas = request.app.state.replicas
    stores = list(config.STORES)

    results = await asyncio.gather(
        *(replicas.get_json(store, "GET", "/stats", timeout=2.0) for store in stores)
    )

    return {
        "stores": dict(zip(stores, results)),
        "pending_deletes": {k: sorted(v) for k, v in request.app.state.pending.snapshot().items()},
    }


# ------------------------------------------------------------------ health

@app.get("/healthz")
async def health_check(request: Request):
    replicas: Replicas = request.app.state.replicas
    stores = list(config.STORES)

    store_results = await asyncio.gather(
        *(replicas.get_json(store, "GET", "/healthz", timeout=1.0) for store in stores)
    )
    cache_ok = await request.app.state.cache.ping()

    store_ok = {store: result is not None for store, result in zip(stores, store_results)}

    # Reads can be served as long as one replica is up; the cache is optional.
    available = any(store_ok.values())

    return JSONResponse(
        status_code=200 if available else 503,
        content={
            "status": "ok" if available else "unavailable",
            "stores": store_ok,
            "cache": cache_ok,
        },
    )


@app.get("/livez")
async def live_check():
    return {"status": "alive"}


@app.get("/metrics")
async def metrics_endpoint():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
