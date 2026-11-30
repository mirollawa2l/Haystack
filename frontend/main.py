
from fastapi import FastAPI, Request
from uuid import uuid4
from datetime import datetime, timezone
import time
import json
import logging
import sys
import asyncio
import httpx

from contextlib import asynccontextmanager
from fastapi.responses import JSONResponse

from .clients import InternalClient
from .config import CONNECT_TIMEOUT, READ_TIMEOUT

from .metrics import (
    REQUESTS_IN_PROGRESS,
    record_request
)

from prometheus_client import (
    generate_latest,
    CONTENT_TYPE_LATEST
)

from fastapi.responses import Response
from .photos import router as photos_router
from .public_metrics import public_metrics

from pathlib import Path
from fastapi.responses import FileResponse

@asynccontextmanager
async def lifespan(app: FastAPI):

    timeout = httpx.Timeout(
        READ_TIMEOUT,
        connect=CONNECT_TIMEOUT,
        pool=CONNECT_TIMEOUT
    )

    limits = httpx.Limits(
        max_connections=100, #max no. of conn managed by pool
        max_keepalive_connections=20 #max idle connections retained for use
    )

    async with httpx.AsyncClient(
        timeout=timeout,
        limits=limits,
        trust_env=False
    ) as client:

        app.state.internal = InternalClient(client)

        yield

app = FastAPI(
    title="Haystack Photo Object Store",
    description="Public API Gateway for Haystack",
    version="1.0.0",
    lifespan=lifespan
)

app.include_router(photos_router)

#lifespan mechanism allows us to initialize shared 
#resources during startup and release them during shutdown.

# Configure structured logging
logger = logging.getLogger("haystack.frontend")
logger.setLevel(logging.INFO)
logger.propagate = False

if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)



@app.middleware("http")
async def request_logging_middleware(
    request: Request,
    call_next
):

    request_id = (
        request.headers.get("X-Request-ID")
        or uuid4().hex
    )

    request.state.request_id = request_id

    start_time = time.perf_counter()

    status_code = 500

    track_metrics = (
        request.url.path != "/metrics"
    )

    if track_metrics:
        REQUESTS_IN_PROGRESS.inc()

    try:

        response = await call_next(request)

        status_code = response.status_code

        response.headers["X-Request-ID"] = (
            request_id
        )

        return response

    finally:

        duration = (
            time.perf_counter() - start_time
        )

        if track_metrics:

            REQUESTS_IN_PROGRESS.dec()

            record_request(
                request,
                status_code,
                duration
            )

        logger.info(json.dumps({

            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            "service": "frontend",

            "request_id": request_id,

            "method": request.method,

            "path": request.url.path,

            "status": status_code,

            "duration_ms": round(
                duration * 1000, 3
            )
        }))


@app.get("/")
async def root():
    return {
        "service": "Haystack API Gateway",
        "status": "running"
    }


@app.get("/livez")
async def liveness_check():
    return {"status": "alive"}



@app.get("/healthz")
async def health_check(request: Request):

    internal = request.app.state.internal

    request_id = request.state.request_id

    directory_ok, photo_access_ok = await asyncio.gather(

        internal.check_service(
            "directory",
            request_id
        ),

        internal.check_service(
            "photo_access",
            request_id
        )
    )

    available = directory_ok and photo_access_ok

    return JSONResponse(

        status_code=200 if available else 503,

        content={
            "status": "ok" if available else "unavailable",
            "services": {
                "directory": directory_ok,
                "photo_access": photo_access_ok
            }
        }
    )


@app.get("/metrics", include_in_schema=False)
async def metrics(request: Request):
    return await public_metrics(request)

@app.get("/ui", include_in_schema=False)
async def photo_console():

    return FileResponse(
        Path(__file__).resolve().parent
        / "static"
        / "index.html",

        media_type="text/html",

        headers={
            "Cache-Control": "no-store"
        }
    )