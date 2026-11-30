
from fastapi import HTTPException
from pydantic import ValidationError

from .clients import InternalClient

from .models import (
    DirectoryRegistration,
    DirectoryMetadata
)


class DirectoryClient:

    def __init__(self, internal: InternalClient):

        self.internal = internal

    @staticmethod
    def _require_success(response, allowed):

        if response.status_code in allowed:
            return

        messages = {
            404: "Photo not found",
            409: "Metadata conflict",
            503: "Directory unavailable",
            504: "Directory timed out"
        }

        if response.status_code in messages:

            raise HTTPException(
                status_code=response.status_code,
                detail=messages[response.status_code]
            )

        raise HTTPException(
            status_code=502,
            detail="Unexpected directory response"
        )

    @staticmethod
    def _parse_metadata(response, photo_id):

        try:

            result = DirectoryMetadata.model_validate(
                response.json()
            )

        except (ValueError, ValidationError) as exc:

            raise HTTPException(
                status_code=502,
                detail="Invalid directory metadata"
            ) from exc

        if (
            result.photo_id != photo_id
            or any(
                not location.strip()
                for location in result.store_locations
            )
            or len(set(result.store_locations))
                != len(result.store_locations)
        ):

            raise HTTPException(
                status_code=502,
                detail="Inconsistent directory metadata"
            )

        return result

    async def register(
        self,
        photo: DirectoryRegistration,
        request_id: str
    ) -> DirectoryMetadata:

        response = await self.internal.request(
            "directory",
            "POST",
            "/directory",
            request_id,
            json=photo.model_dump()
        )

        self._require_success(
            response, (200, 201)
        )

        result = self._parse_metadata(
            response, photo.photo_id
        )

        if (
            result.status != "active"
            or result.store_locations != photo.store_locations
            or result.filename != photo.filename
            or result.content_type != photo.content_type
            or result.metadata != photo.metadata
        ):

            raise HTTPException(
                status_code=502,
                detail="Directory registration inconsistent"
            )

        return result

    async def get(
        self,
        photo_id: str,
        request_id: str,
        include_deleted: bool = False
    ) -> DirectoryMetadata:

        params = {}

        if include_deleted:
            params["include_deleted"] = "true"

        response = await self.internal.request(
            "directory",
            "GET",
            f"/directory/{photo_id}",
            request_id,
            params=params
        )

        self._require_success(
            response, (200,)
        )

        result = self._parse_metadata(
            response, photo_id
        )

        if (
            not include_deleted
            and result.status != "active"
        ):

            raise HTTPException(
                status_code=404,
                detail="Photo not found"
            )

        return result

    async def delete(
        self,
        photo_id: str,
        request_id: str
    ) -> None:

        response = await self.internal.request(
            "directory",
            "DELETE",
            f"/directory/{photo_id}",
            request_id
        )

        self._require_success(
            response, (204,)
        )
