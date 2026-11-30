
from fastapi import FastAPI
from app.database import init_db, get_connection
from app.routes import router
from fastapi import Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from app.routes import CACHE_HITS, CACHE_MISSES

app = FastAPI(
    title="Haystack Directory",
    description="Photo metadata and location service",
    version="1.0"
)


@app.on_event("startup")
def startup():
    init_db()


app.include_router(router)


@app.get("/healthz")
def health_check():

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")

        return {
            "status": "healthy",
            "service": "directory"
        }

    finally:
        connection.close()


@app.get("/livez")
def live_check():
    return {"status": "alive"}
@app.get("/metrics")
def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )
