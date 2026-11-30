
import logging

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from typing import Any
from psycopg2.extras import RealDictCursor, Json
from psycopg2 import Error
from prometheus_client import Counter

from app.database import get_connection
from app.redis_cache import (
    get_cached_photo,
    set_cached_photo,
    delete_cached_photo
)

router = APIRouter()
logger = logging.getLogger("directory")

CACHE_HITS = Counter(
    "haystack_directory_cache_hits_total",
    "Number of Directory metadata cache hits"
)

CACHE_MISSES = Counter(
    "haystack_directory_cache_misses_total",
    "Number of Directory metadata cache misses"
)


class PhotoMetadata(BaseModel):
    photo_id: str
    store_locations: list[str] = Field(min_length=1)
    filename: str | None = None
    content_type: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


def database_unavailable():
    return HTTPException(
        status_code=503,
        detail="Directory database is unavailable"
    )


def photo_not_found():
    return HTTPException(
        status_code=404,
        detail="Photo not found"
    )


def photo_conflict():
    return HTTPException(
        status_code=409,
        detail="Photo ID already exists with different or deleted metadata"
    )


@router.post("/directory")
def register_photo(photo: PhotoMetadata):
    connection = None

    try:
        connection = get_connection()

        with connection.cursor(cursor_factory=RealDictCursor) as cursor:

            # Insert only if this photo ID has never existed.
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
                ON CONFLICT (photo_id) DO NOTHING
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

            # A new photo was registered.
            if result is not None:
                connection.commit()

                delete_cached_photo(photo.photo_id)

                return Response(
                    content=__import__("json").dumps(dict(result)),
                    status_code=201,
                    media_type="application/json"
                )

            # The ID already exists. Lock the existing row.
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
                FOR UPDATE
            """, (photo.photo_id,))

            existing = cursor.fetchone()

            if existing is None:
                connection.rollback()
                raise database_unavailable()

            existing = dict(existing)

            # Deleted IDs must never be reactivated.
            if existing["status"] == "deleted":
                connection.commit()
                raise photo_conflict()

            # Identical registration is safe to repeat.
            identical = (
                existing["store_locations"] == photo.store_locations
                and existing["filename"] == photo.filename
                and existing["content_type"] == photo.content_type
                and existing["metadata"] == photo.metadata
            )

            if not identical:
                connection.commit()
                raise photo_conflict()

            connection.commit()

            return existing

    except HTTPException:
        raise

    except Error as error:
        if connection:
            connection.rollback()

        logger.error("Database registration error: %s", str(error))
        raise database_unavailable()

    finally:
        if connection:
            connection.close()


@router.get("/directory/{photo_id}")
def get_photo(photo_id: str, include_deleted: bool = False):

    connection = None

    try:
        connection = get_connection()

        with connection.cursor(cursor_factory=RealDictCursor) as cursor:

            # Tombstone retrieval always goes directly to PostgreSQL.
            if include_deleted:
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
                """, (photo_id,))

                result = cursor.fetchone()

                connection.commit()

                if result is None:
                    raise photo_not_found()

                return dict(result)

            # Lock the row so DELETE cannot change its status
            # while this GET is checking and using the cache.
            cursor.execute("""
                SELECT status
                FROM photos
                WHERE photo_id = %s
                FOR SHARE
            """, (photo_id,))

            status_result = cursor.fetchone()

            if status_result is None:
                connection.commit()
                raise photo_not_found()

            if status_result["status"] == "deleted":
                connection.commit()
                delete_cached_photo(photo_id)
                raise photo_not_found()

            # PostgreSQL confirms that this ID is active.
            # Only now can Redis metadata be trusted.
            cached = get_cached_photo(photo_id)

            if cached is not None and cached.get("status") == "active":
                CACHE_HITS.inc()
                connection.commit()
                return cached

            CACHE_MISSES.inc()

            # Cache miss: retrieve full metadata from PostgreSQL.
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
            """, (photo_id,))

            result = cursor.fetchone()

            if result is None:
                connection.commit()
                raise photo_not_found()

            result = dict(result)

            set_cached_photo(photo_id, result)

            connection.commit()

            return result

    except HTTPException:
        raise

    except Error as error:
        if connection:
            connection.rollback()

        logger.error("Database retrieval error: %s", str(error))
        raise database_unavailable()

    finally:
        if connection:
            connection.close()


@router.delete("/directory/{photo_id}", status_code=204)
def delete_photo(photo_id: str):

    connection = None

    try:
        connection = get_connection()

        with connection.cursor(cursor_factory=RealDictCursor) as cursor:

            # Lock the row so simultaneous deletions are safe.
            cursor.execute("""
                SELECT status
                FROM photos
                WHERE photo_id = %s
                FOR UPDATE
            """, (photo_id,))

            result = cursor.fetchone()

            if result is None:
                connection.commit()
                raise photo_not_found()

            if result["status"] == "active":
                cursor.execute("""
                    UPDATE photos
                    SET status = 'deleted'
                    WHERE photo_id = %s
                """, (photo_id,))

        connection.commit()

    except HTTPException:
        raise

    except Error as error:
        if connection:
            connection.rollback()

        logger.error("Database deletion error: %s", str(error))
        raise database_unavailable()

    finally:
        if connection:
            connection.close()

    # Database deletion is authoritative.
    # Even if Redis is unavailable, GET checks PostgreSQL first.
    delete_cached_photo(photo_id)

    return Response(status_code=204)
