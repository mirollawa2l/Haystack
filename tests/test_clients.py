
import unittest
import httpx

from fastapi import HTTPException
from frontend.clients import InternalClient


class TestInternalClient(unittest.IsolatedAsyncioTestCase):

    async def test_successful_request(self):

        async def mock_handler(request):

            self.assertEqual(
                request.headers["X-Request-ID"],
                "test-123"
            )

            self.assertEqual(
                request.url.path,
                "/internal/metadata/123"
            )

            return httpx.Response(
                200,
                json={
                    "id": "123",
                    "replicas": ["store1", "store2"],
                    "deleted": False
                }
            )

        transport = httpx.MockTransport(mock_handler)

        async with httpx.AsyncClient(
            transport=transport
        ) as client:

            internal = InternalClient(client)

            response = await internal.request(
                "directory",
                "GET",
                "/internal/metadata/123",
                "test-123"
            )

            self.assertEqual(response.status_code, 200)

            self.assertEqual(
                response.json()["id"],
                "123"
            )

    async def test_unknown_photo(self):

        async def mock_handler(request):

            return httpx.Response(404)

        transport = httpx.MockTransport(mock_handler)

        async with httpx.AsyncClient(
            transport=transport
        ) as client:

            internal = InternalClient(client)

            response = await internal.request(
                "directory",
                "GET",
                "/internal/metadata/unknown",
                "test-456"
            )

            self.assertEqual(response.status_code, 404)

    async def test_connection_failure(self):

        async def mock_handler(request):

            raise httpx.ConnectError(
                "Connection refused",
                request=request
            )

        transport = httpx.MockTransport(mock_handler)

        async with httpx.AsyncClient(
            transport=transport
        ) as client:

            internal = InternalClient(client)

            with self.assertRaises(HTTPException) as error:

                await internal.request(
                    "directory",
                    "GET",
                    "/healthz",
                    "test-789"
                )

            self.assertEqual(
                error.exception.status_code,
                503
            )

    async def test_timeout(self):

        async def mock_handler(request):

            raise httpx.ReadTimeout(
                "Request timed out",
                request=request
            )

        transport = httpx.MockTransport(mock_handler)

        async with httpx.AsyncClient(
            transport=transport
        ) as client:

            internal = InternalClient(client)

            with self.assertRaises(HTTPException) as error:

                await internal.request(
                    "photo_access",
                    "GET",
                    "/healthz",
                    "test-timeout"
                )

            self.assertEqual(
                error.exception.status_code,
                504
            )


if __name__ == "__main__":
    unittest.main()
