
import asyncio
import httpx

from fastapi import HTTPException

from .config import (
    DIRECTORY_URL,
    PHOTO_ACCESS_URL
)


class InternalClient:

    def __init__(self, client: httpx.AsyncClient):

        self.client = client

        self.services = {
            "directory": DIRECTORY_URL,
            "photo_access": PHOTO_ACCESS_URL
        }

    async def request(
        self,
        service: str,
        method: str,
        path: str,
        request_id: str,
        **kwargs #allows us to pass additional named arguments to the HTTP client without defining a different function for every HTTP request
    ):

        base_url = self.services[service]

        url = base_url.rstrip("/") + path

        headers = dict(kwargs.pop("headers", {}))

        headers["X-Request-ID"] = request_id

        try:

            response = await self.client.request(
                method=method,
                url=url,
                headers=headers,
                **kwargs
            )

            return response

        except httpx.TimeoutException as exc:

            raise HTTPException(
                status_code=504,
                detail=f"{service} timed out"
            ) from exc

        except httpx.RequestError as exc:

            raise HTTPException(
                status_code=503,
                detail=f"{service} is unavailable"
            ) from exc

    async def check_service(
        self,
        service: str,
        request_id: str
    ) -> bool:

        try:

            response = await asyncio.wait_for(
                self.request(
                    service=service,
                    method="GET",
                    path="/healthz",
                    request_id=request_id
                ),
                timeout=2.0
            )

            return response.status_code == 200

        except (HTTPException, asyncio.TimeoutError):

            return False
