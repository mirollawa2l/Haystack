"""Redis/Valkey cache (cache1) in front of the photo stores.

Every failure is swallowed: a dead or partitioned cache only turns hits into
misses, it never fails a read.
"""

import asyncio

import redis.asyncio as redis
from redis.exceptions import RedisError

from .config import CACHE_MAX_OBJECT_BYTES, CACHE_TTL_SECONDS, CACHE_URL, SIZES
from .metrics import CACHE_ERRORS


_ERRORS = (RedisError, OSError, asyncio.TimeoutError)


def _key(photo_id: str, size: str) -> str:
    return f"photo:{photo_id}:{size}"


class PhotoCache:

    def __init__(self):
        self.redis = redis.Redis.from_url(
            CACHE_URL,
            socket_connect_timeout=0.3,
            socket_timeout=0.5,
            retry_on_timeout=False,
            health_check_interval=10,
        )

    async def get(self, photo_id: str, size: str) -> bytes | None:
        try:
            return await self.redis.get(_key(photo_id, size))
        except _ERRORS:
            CACHE_ERRORS.labels("get").inc()
            return None

    async def set(self, photo_id: str, size: str, data: bytes) -> None:
        if len(data) > CACHE_MAX_OBJECT_BYTES:
            return

        try:
            await self.redis.set(_key(photo_id, size), data, ex=CACHE_TTL_SECONDS)
        except _ERRORS:
            CACHE_ERRORS.labels("set").inc()

    async def invalidate(self, photo_id: str) -> bool:
        """Drop every size of the photo. Returns False if the cache was unreachable."""
        try:
            await self.redis.delete(*(_key(photo_id, size) for size in SIZES))
            return True
        except _ERRORS:
            CACHE_ERRORS.labels("delete").inc()
            return False

    async def ping(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except _ERRORS:
            return False

    async def close(self) -> None:
        try:
            await self.redis.aclose()
        except _ERRORS:
            pass
