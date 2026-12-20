"""Public metadata returned for documents and uploaded versions."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DocumentVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version_number: int
    original_filename: str
    media_type: str
    size_bytes: int
    checksum_sha256: str
    status: str
    created_at: datetime


class DocumentUploadResponse(BaseModel):
    document_id: UUID
    workspace_id: UUID
    title: str
    version: DocumentVersionResponse


class DocumentVersionUploadResponse(BaseModel):
    document_id: UUID
    workspace_id: UUID
    title: str
    version: DocumentVersionResponse
