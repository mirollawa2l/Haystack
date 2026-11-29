import os


DIRECTORY_URL = os.getenv(
    "DIRECTORY_URL",
    "http://directory:8000"
)

PHOTO_ACCESS_URL = os.getenv(
    "PHOTO_ACCESS_URL",
    "http://photo_access:8000"
)

CONNECT_TIMEOUT = float(
    os.getenv("CONNECT_TIMEOUT", "1.0")
)

READ_TIMEOUT = float(
    os.getenv("READ_TIMEOUT", "5.0")
)