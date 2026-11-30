
import json
import logging
import time
import uuid

from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import JSONResponse
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from psycopg2 import Error

from app.database import init_db, get_connection
from app.routes import router


# Structured JSON logging
class JSONFormatter(logging.Formatter):

    def format(self, record):
        log_data = {
            "service": "directory",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": getattr(record, "request_id", None),
            "method": getattr(record, "method", None),
            "path": getattr(record, "path", None),
            "status": getattr(record, "status", None),
            "duration_ms": getattr(record, "duration_ms", None),
            "level": record.levelname,
            "message": record.getMessage()
        }

        return json.dumps(log_data)


logger = logging.getLogger("directory")
logger.setLevel(logging.INFO)
logger.propagate = False

if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    logger.addHandler(handler)


app = FastAPI(
    title="Haystack Directory",
    description="Photo metadata and location service",
    version="1.0"
)


@app.on_event("startup")
def startup():
    init_db()


app.include_router(router)


# Request ID propagation and request logging
@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):

    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())

    request.state.request_id = request_id

    start_time = time.perf_counter()
    status_code = 500

    try:
        response = await call_next(request)
        status_code = response.status_code

    except Exception:
        response = JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"}
        )

    duration_ms = round(
        (time.perf_counter() - start_time) * 1000,
        2
    )

    response.headers["X-Request-ID"] = request_id

    logger.info(
        "Request completed",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": status_code,
            "duration_ms": duration_ms
        }
    )

    return response


@app.get("/healthz")
def health_check():

    connection = None

    try:
        connection = get_connection()

        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")

        return {
            "status": "healthy",
            "service": "directory"
        }

    except Error:
        raise HTTPException(
            status_code=503,
            detail="Directory database is unavailable"
        )

    finally:
        if connection:
            connection.close()


@app.get("/livez")
def live_check():

    return {
        "status": "alive",
        "service": "directory"
    }


@app.get("/metrics")
def metrics():

    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )
