from prometheus_client import Counter

CACHE_HITS = Counter(
    "haystack_cache_hits_total",
    "Number of directory cache hits"
)

CACHE_MISSES = Counter(
    "haystack_cache_misses_total",
    "Number of directory cache misses"
)
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from psycopg2.extras import RealDictCursor, Json

from app.database import get_connection
from app.redis_cache import (
    get_cached_photo,
    set_cached_photo,
    delete_cached_photo
)


router = APIRouter()


class PhotoMetadata(BaseModel):
    photo_id: str
    store_locations: list[str] = Field(min_length=1)
    filename: str | None = None
    content_type: str | None = None
    metadata: dict = Field(default_factory=dict)


# REGISTER A PHOTO
@router.post("/directory", status_code=201)
def register_photo(photo: PhotoMetadata):

    connection = get_connection()

    try:
        with connection.cursor(
    cursor_factory=RealDictCursor
) as cursor:

            cursor.execute("""
                INSERT INTO photos (
                    photo_id,
                    store_locations,
                    filename,
                    content_type,
                    metadata,
                    status
                )
                VALUES (%s, %s, %s, %s, %s, 'active')

                ON CONFLICT (photo_id)
                DO UPDATE SET
                    store_locations = EXCLUDED.store_locations,
                    filename = EXCLUDED.filename,
                    content_type = EXCLUDED.content_type,
                    metadata = EXCLUDED.metadata,
                    status = 'active'

                RETURNING
                    photo_id,
                    store_locations,
                    filename,
                    content_type,
                    metadata,
                    status,
                    created_at::text AS created_at
            """, (
                photo.photo_id,
                Json(photo.store_locations),
                photo.filename,
                photo.content_type,
                Json(photo.metadata)
            ))

            result = cursor.fetchone()

        connection.commit()

        result = dict(result)

        delete_cached_photo(photo.photo_id)

        return result

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# GET PHOTO INFORMATION
@router.get("/directory/{photo_id}")
def get_photo(photo_id: str):

    # First check Redis
    cached = get_cached_photo(photo_id)
    if cached is not None and cached.get("status") == "active":
        CACHE_HITS.inc()
        return cached

    CACHE_MISSES.inc()

    # Cache MISS: Search PostgreSQL
    connection = get_connection()

    try:
        with connection.cursor(
            cursor_factory=RealDictCursor
        ) as cursor:

            cursor.execute("""
                SELECT
                    photo_id,
                    store_locations,
                    filename,
                    content_type,
                    metadata,
                    status,
                    created_at::text AS created_at
                FROM photos
                WHERE photo_id = %s
                AND status = 'active'
            """, (photo_id,))

            result = cursor.fetchone()

        if result is None:
            delete_cached_photo(photo_id)
            raise HTTPException(
                status_code=404,
                detail="Photo not found"
            )

        result = dict(result)

        # Save result in Redis
        set_cached_photo(photo_id, result)

        return result

    finally:
        connection.close()


# DELETE A PHOTO
@router.delete("/directory/{photo_id}", status_code=204)
def delete_photo(photo_id: str):

    connection = get_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE photos
                SET status = 'deleted'
                WHERE photo_id = %s
                AND status = 'active'
            """, (photo_id,))

            if cursor.rowcount == 0:
                connection.rollback()
                raise HTTPException(
                    status_code=404,
                    detail="Photo not found"
                )

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    # Invalidate Redis after successful deletion
    delete_cached_photo(photo_id)

    return Response(status_code=204)
