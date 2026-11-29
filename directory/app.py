import json
import os
import time
from typing import List, Optional

import psycopg
import redis
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://haystack:haystack@dir_db:5432/haystack_dir")
REDIS_HOST = os.getenv("REDIS_HOST", "dir_cache")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "300"))

app = FastAPI(title="Haystack Directory Service")

cache_client: Optional[redis.Redis] = None


class PhotoRecordIn(BaseModel):
    id: str
    replicas: List[str]
    sizes: List[str] = ["full", "thumb"]
    content_type: str = "image/webp"
    version: int = 1


class PhotoRecordOut(BaseModel):
    id: str
    replicas: List[str]
    sizes: List[str]
    content_type: str
    version: int
    deleted: bool


def get_db_conn():
    return psycopg.connect(DATABASE_URL, autocommit=True)


def init_db_and_cache(max_attempts: int = 30):
    global cache_client
    cache_client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)

    for attempt in range(1, max_attempts + 1):
        try:
            cache_client.ping()
            with get_db_conn() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS photo_metadata (
                        id TEXT PRIMARY KEY,
                        replicas JSONB NOT NULL,
                        sizes JSONB NOT NULL,
                        content_type TEXT NOT NULL,
                        version INTEGER NOT NULL DEFAULT 1,
                        deleted BOOLEAN NOT NULL DEFAULT FALSE,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )
            return
        except Exception as exc:
            if attempt == max_attempts:
                raise RuntimeError(f"Failed to initialize DB/cache after {max_attempts} attempts: {exc}") from exc
            time.sleep(1)


@app.on_event("startup")
def on_startup():
    init_db_and_cache()


def _cache_key(photo_id: str) -> str:
    return f"dir:photo:{photo_id}"


def _fetch_from_db(photo_id: str) -> Optional[dict]:
    with get_db_conn() as conn:
        row = conn.execute(
            """
            SELECT id, replicas, sizes, content_type, version, deleted
            FROM photo_metadata
            WHERE id = %s
            """,
            (photo_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "replicas": row[1],
        "sizes": row[2],
        "content_type": row[3],
        "version": row[4],
        "deleted": row[5],
    }


@app.get("/healthz")
def healthz():
    try:
        if cache_client is not None:
            cache_client.ping()
        with get_db_conn() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"unhealthy: {exc}")


@app.post("/records", status_code=201, response_model=PhotoRecordOut)
@app.put("/records/{photo_id}", response_model=PhotoRecordOut)
def upsert_record(record: PhotoRecordIn, photo_id: Optional[str] = None):
    rid = photo_id or record.id
    if rid != record.id:
        raise HTTPException(status_code=400, detail="id mismatch between path and body")

    with get_db_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO photo_metadata (id, replicas, sizes, content_type, version, deleted, updated_at)
            VALUES (%s, %s::jsonb, %s::jsonb, %s, %s, FALSE, NOW())
            ON CONFLICT (id) DO UPDATE SET
                replicas = EXCLUDED.replicas,
                sizes = EXCLUDED.sizes,
                content_type = EXCLUDED.content_type,
                version = EXCLUDED.version,
                deleted = FALSE,
                updated_at = NOW()
            RETURNING id, replicas, sizes, content_type, version, deleted
            """,
            (
                rid,
                json.dumps(record.replicas),
                json.dumps(record.sizes),
                record.content_type,
                record.version,
            ),
        ).fetchone()

    payload = {
        "id": row[0],
        "replicas": row[1],
        "sizes": row[2],
        "content_type": row[3],
        "version": row[4],
        "deleted": row[5],
    }

    # Invalidate/refresh cache on create or replace so stale metadata isn't served
    if cache_client is not None:
        try:
            cache_client.delete(_cache_key(rid))
            cache_client.setex(_cache_key(rid), CACHE_TTL_SECONDS, json.dumps(payload))
        except Exception:
            pass

    return payload


@app.get("/records/{photo_id}", response_model=PhotoRecordOut)
def get_record(photo_id: str):
    key = _cache_key(photo_id)

    # 1. Check directory cache first
    if cache_client is not None:
        try:
            cached = cache_client.get(key)
            if cached:
                data = json.loads(cached)
                if data.get("deleted"):
                    raise HTTPException(status_code=404, detail="photo deleted")
                return data
        except HTTPException:
            raise
        except Exception:
            # Fallback to DB if directory cache is unavailable
            pass

    # 2. Cache miss -> read from metadata DB
    data = _fetch_from_db(photo_id)
    if not data:
        raise HTTPException(status_code=404, detail="photo not found")

    if cache_client is not None:
        try:
            cache_client.setex(key, CACHE_TTL_SECONDS, json.dumps(data))
        except Exception:
            pass

    if data["deleted"]:
        raise HTTPException(status_code=404, detail="photo deleted")

    return data


@app.delete("/records/{photo_id}", status_code=204)
def delete_record(photo_id: str):
    with get_db_conn() as conn:
        cur = conn.execute(
            """
            UPDATE photo_metadata
            SET deleted = TRUE, updated_at = NOW()
            WHERE id = %s
            """,
            (photo_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="photo not found")

    # Explicitly evict from cache so deleted photos immediately fail lookups
    if cache_client is not None:
        try:
            cache_client.delete(_cache_key(photo_id))
        except Exception:
            pass

    return Response(status_code=204)