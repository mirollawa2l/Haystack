import os


def _parse_stores(raw: str) -> dict[str, str]:
    """"store1=http://store1:8000,store2=http://store2:8000" -> {name: url}"""
    stores = {}

    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        name, _, url = item.partition("=")
        stores[name.strip()] = url.strip().rstrip("/")

    return stores


STORES = _parse_stores(
    os.getenv("STORE_URLS", "store1=http://store1:8000,store2=http://store2:8000")
)

CACHE_URL = os.getenv("CACHE_URL", "redis://cache1:6379/0")
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "3600"))
CACHE_MAX_OBJECT_BYTES = int(os.getenv("CACHE_MAX_OBJECT_BYTES", str(2 * 1024 * 1024)))

# Haystack writes synchronously to every replica; lower this to trade
# durability for upload availability while a store is down.
MIN_WRITE_REPLICAS = int(os.getenv("MIN_WRITE_REPLICAS", str(len(STORES))))

SIZES = ("full", "thumb")
FULL_MAX_DIM = int(os.getenv("FULL_MAX_DIM", "2048"))
THUMB_MAX_DIM = int(os.getenv("THUMB_MAX_DIM", "128"))
FULL_QUALITY = int(os.getenv("FULL_QUALITY", "90"))
THUMB_QUALITY = int(os.getenv("THUMB_QUALITY", "75"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)))

CONNECT_TIMEOUT = float(os.getenv("CONNECT_TIMEOUT", "0.5"))
READ_TIMEOUT = float(os.getenv("READ_TIMEOUT", "2.0"))

# After a failed request a store is tried last for this many seconds.
STORE_DOWN_SECONDS = float(os.getenv("STORE_DOWN_SECONDS", "3"))

DATA_DIR = os.getenv("DATA_DIR", "/data")
DELETE_RETRY_SECONDS = float(os.getenv("DELETE_RETRY_SECONDS", "5"))
