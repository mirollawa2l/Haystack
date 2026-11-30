from typing import Literal
import os
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError
from .clients import InternalClient

STORES = tuple(s.strip() for s in os.getenv('PHOTO_STORE_NAMES', 'store1,store2').split(',') if s.strip())

class Variant(BaseModel):
    bytes: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)

class PhotoReceipt(BaseModel):
    photo_id: str
    store_locations: list[str]
    failed_locations: list[str]
    content_type: Literal['image/webp']
    sizes: dict[str, Variant]

class PhotoClient:
    def __init__(self, internal: InternalClient):
        self.internal = internal

    @staticmethod
    def require(response, allowed):
        if response.status_code in allowed:
            return
        if response.status_code in (400, 404, 413, 415, 422, 503, 504):
            raise HTTPException(response.status_code, 'Photo access rejected or could not complete the operation')
        raise HTTPException(502, 'Unexpected photo access response')

    async def upload(self, photo_id, data, request_id):
        response = await self.internal.request('photo_access', 'PUT', f'/photos/{photo_id}', request_id,
            content=data, headers={'Content-Type': 'image/png'}, timeout=httpx.Timeout(20.0, connect=1.0, pool=1.0))
        self.require(response, (201,))
        try:
            receipt = PhotoReceipt.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise HTTPException(502, 'Invalid storage receipt') from exc
        if (receipt.photo_id != photo_id or set(receipt.sizes) != {'full','thumb'}
                or set(receipt.store_locations) != set(STORES)
                or len(receipt.store_locations) != len(STORES) or receipt.failed_locations):
            raise HTTPException(502, 'Inconsistent storage receipt')
        return receipt

    async def get(self, photo_id, size, locations, request_id):
        if not locations or not set(locations).issubset(STORES):
            raise HTTPException(502, 'Unknown storage location in directory')
        response = await self.internal.request('photo_access', 'GET', f'/photos/{photo_id}', request_id,
            params={'size': size, 'locations': ','.join(locations)},
            timeout=httpx.Timeout(12.0, connect=1.0, pool=1.0))
        self.require(response, (200,))
        if response.headers.get('Content-Type','').split(';')[0].lower() != 'image/webp' or not response.content:
            raise HTTPException(502, 'Invalid stored image response')
        return response

    async def delete(self, photo_id, request_id):
        response = await self.internal.request('photo_access', 'DELETE', f'/photos/{photo_id}', request_id,
            timeout=httpx.Timeout(12.0, connect=1.0, pool=1.0))
        self.require(response, (204,))
        return response.headers.get('X-Pending-Targets')
