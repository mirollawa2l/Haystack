
import os
import json
import logging
import redis

from redis.exceptions import RedisError

logger = logging.getLogger("directory")

REDIS_URL = os.getenv(
    "REDIS_URL",
    "redis://directory_cache:6379/0"
)

cache = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=0.5,
    socket_timeout=0.5
)


def get_cached_photo(photo_id):
    try:
        data = cache.get(f"photo:{photo_id}")

        if data is None:
            return None

        return json.loads(data)

    except (RedisError, ValueError) as error:
        logger.warning(
            "Directory Redis read failed: %s",
            str(error)
        )
        return None


def set_cached_photo(photo_id, photo_data):
    try:
        cache.set(
            f"photo:{photo_id}",
            json.dumps(photo_data),
            ex=300
        )
        return True

    except (RedisError, TypeError, ValueError) as error:
        logger.warning(
            "Directory Redis write failed: %s",
            str(error)
        )
        return False


def delete_cached_photo(photo_id):
    try:
        cache.delete(f"photo:{photo_id}")
        return True

    except RedisError as error:
        logger.error(
            "Directory Redis invalidation failed for %s: %s",
            photo_id,
            str(error)
        )
        return False


def check_cache():
    try:
        return cache.ping()

    except RedisError:
        return False
