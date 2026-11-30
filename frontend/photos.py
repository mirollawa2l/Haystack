import logging
import json
import re
from typing import Literal
from uuid import uuid4
from fastapi import APIRouter, HTTPException, Request, Response
from .directory_client import DirectoryClient
from .models import DirectoryRegistration, UploadResult
from .photo_client import PhotoClient

router = APIRouter()
logger = logging.getLogger('haystack.frontend')
MAX_UPLOAD = 20 * 1024 * 1024
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def validate_id(photo_id):
    if not re.fullmatch(r'[0-9a-f]{32}', photo_id):
        raise HTTPException(404, 'Photo not found')


def clients(request):
    internal = request.app.state.internal
    return DirectoryClient(internal), PhotoClient(internal), request.state.request_id


@router.post('/photos', status_code=201, response_model=UploadResult)
async def upload_photo(request: Request):
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'image/png':
        raise HTTPException(415, 'Expected image/png')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, 'Image too large')
        body.extend(chunk)
    if not body.startswith(PNG_SIGNATURE):
        raise HTTPException(400, 'Invalid PNG signature')
    directory, storage, request_id = clients(request)
    photo_id = uuid4().hex
    phase = 'storage'
    try:
        receipt = await storage.upload(photo_id, bytes(body), request_id)
        phase = 'directory'
        await directory.register(DirectoryRegistration(
            photo_id=photo_id, store_locations=receipt.store_locations,
            content_type=receipt.content_type,
            metadata={'sizes': {k:v.model_dump() for k,v in receipt.sizes.items()}}), request_id)
    except HTTPException as exc:
        # A timeout can mean the write committed. Never blindly delete a possibly registered photo.
        logger.warning(json.dumps({'event':'upload_not_confirmed','photo_id':photo_id,
            'request_id':request_id,'phase':phase,'status':exc.status_code}))
        raise
    return UploadResult(id=photo_id)


@router.get('/photos/{photo_id}')
async def read_photo(photo_id: str, request: Request, size: Literal['full','thumb']='full'):
    validate_id(photo_id)
    directory, storage, request_id = clients(request)
    metadata = await directory.get(photo_id, request_id)
    response = await storage.get(photo_id, size, metadata.store_locations, request_id)
    headers = {'Cache-Control':'no-store'}
    for name in ('X-Cache','X-Served-By'):
        if name in response.headers:
            headers[name] = response.headers[name]
    return Response(content=response.content, media_type='image/webp', headers=headers)


@router.delete('/photos/{photo_id}', status_code=204, response_class=Response)
async def delete_photo(photo_id: str, request: Request):
    validate_id(photo_id)
    directory, storage, request_id = clients(request)
    await directory.get(photo_id, request_id, include_deleted=True)
    await directory.delete(photo_id, request_id)
    try:
        pending = await storage.delete(photo_id, request_id)
    except HTTPException as exc:
        logger.warning(json.dumps({'event':'cleanup_not_confirmed','photo_id':photo_id,
            'request_id':request_id,'status':exc.status_code}))
        raise
    # 204 means the directory tombstone is committed and cleanup was accepted.
    # The coordinator may have durably queued unavailable targets.
    return Response(status_code=204, headers={'X-Pending-Targets':pending} if pending else None)
