
import os
import json
import redis
from redis.exceptions import RedisError


REDIS_URL = os.getenv(
    "REDIS_URL",
    "redis://localhost:6380/0"
)

cache = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True
)


def get_cached_photo(photo_id):
    try:
        key = f"photo:{photo_id}"
        data = cache.get(key)

        if data is None:
            return None

        return json.loads(data)

    except (RedisError, ValueError):
        return None


def set_cached_photo(photo_id, photo_data):
    try:
        cache.set(
            f"photo:{photo_id}",
            json.dumps(photo_data),
            ex=300
        )
    except RedisError:
        pass


def delete_cached_photo(photo_id):
    try:
        key = f"photo:{photo_id}"
        cache.delete(key)

    except RedisError:
        pass


def check_cache():
    try:
        return cache.ping()
    except RedisError:
        return False
