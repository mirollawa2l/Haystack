
import unittest
import httpx

from unittest.mock import AsyncMock
from fastapi import HTTPException

from frontend.clients import InternalClient
from frontend.directory_client import DirectoryClient
from frontend.models import DirectoryRegistration


PHOTO_ID = "a" * 32


def metadata(status="active"):
    return {
        "photo_id": PHOTO_ID,
        "store_locations": ["store1", "store2"],
        "filename": None,
        "content_type": "image/webp",
        "metadata": {},
        "status": status,
        "created_at": "2026-11-30 18:00:00"
    }


class TestDirectoryClient(
    unittest.IsolatedAsyncioTestCase
):

    def setUp(self):
        self.internal = AsyncMock(
            spec=InternalClient
        )

        self.directory = DirectoryClient(
            self.internal
        )

    async def test_registration(self):

        self.internal.request.return_value = (
            httpx.Response(201, json=metadata())
        )

        photo = DirectoryRegistration(
            photo_id=PHOTO_ID,
            store_locations=["store1", "store2"],
            content_type="image/webp"
        )

        result = await self.directory.register(
            photo, "test-register"
        )

        self.assertEqual(
            result.photo_id, PHOTO_ID
        )

        self.internal.request.assert_awaited_once_with(
            "directory",
            "POST",
            "/directory",
            "test-register",
            json=photo.model_dump()
        )

    async def test_active_lookup(self):

        self.internal.request.return_value = (
            httpx.Response(200, json=metadata())
        )

        result = await self.directory.get(
            PHOTO_ID, "test-read"
        )

        self.assertEqual(
            result.status, "active"
        )

        self.assertEqual(
            result.store_locations,
            ["store1", "store2"]
        )

    async def test_unknown_photo(self):

        self.internal.request.return_value = (
            httpx.Response(404)
        )

        with self.assertRaises(HTTPException) as error:

            await self.directory.get(
                PHOTO_ID, "test-unknown"
            )

        self.assertEqual(
            error.exception.status_code, 404
        )

    async def test_deleted_photo(self):

        self.internal.request.return_value = (
            httpx.Response(
                200, json=metadata("deleted")
            )
        )

        with self.assertRaises(HTTPException) as error:

            await self.directory.get(
                PHOTO_ID, "test-deleted"
            )

        self.assertEqual(
            error.exception.status_code, 404
        )

    async def test_tombstone_lookup(self):

        self.internal.request.return_value = (
            httpx.Response(
                200, json=metadata("deleted")
            )
        )

        result = await self.directory.get(
            PHOTO_ID,
            "test-tombstone",
            include_deleted=True
        )

        self.assertEqual(
            result.status, "deleted"
        )

        self.internal.request.assert_awaited_once_with(
            "directory",
            "GET",
            f"/directory/{PHOTO_ID}",
            "test-tombstone",
            params={"include_deleted": "true"}
        )

    async def test_invalid_metadata(self):

        self.internal.request.return_value = (
            httpx.Response(
                200, json={"invalid": True}
            )
        )

        with self.assertRaises(HTTPException) as error:

            await self.directory.get(
                PHOTO_ID, "test-invalid"
            )

        self.assertEqual(
            error.exception.status_code, 502
        )

    async def test_deletion(self):

        self.internal.request.return_value = (
            httpx.Response(204)
        )

        result = await self.directory.delete(
            PHOTO_ID, "test-delete"
        )

        self.assertIsNone(result)

        self.internal.request.assert_awaited_once_with(
            "directory",
            "DELETE",
            f"/directory/{PHOTO_ID}",
            "test-delete"
        )

    async def test_directory_unavailable(self):

        self.internal.request.return_value = (
            httpx.Response(503)
        )

        with self.assertRaises(HTTPException) as error:

            await self.directory.get(
                PHOTO_ID, "test-unavailable"
            )

        self.assertEqual(
            error.exception.status_code, 503
        )


if __name__ == "__main__":
    unittest.main()
