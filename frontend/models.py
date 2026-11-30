
from typing import Literal

from pydantic import BaseModel, Field


class DirectoryRegistration(BaseModel):

    photo_id: str

    store_locations: list[str] = Field(
        min_length=1
    )

    filename: str | None = None

    content_type: str | None = None

    metadata: dict = Field(
        default_factory=dict
    )


class DirectoryMetadata(DirectoryRegistration):

    status: Literal["active", "deleted"]

    created_at: str | None = None


class UploadResult(BaseModel):

    id: str
