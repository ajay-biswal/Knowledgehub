"""Secure document and document-version upload endpoints."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.api.dependencies.auth import (
    WorkspaceAccess,
    require_document_workspace_permission,
    require_workspace_permission,
)
from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.infrastructure.storage import DocumentStorage
from knowledgehub.models import Document, DocumentVersion
from knowledgehub.schemas.documents import (
    DocumentUploadResponse,
    DocumentVersionResponse,
    DocumentVersionUploadResponse,
)
from knowledgehub.services.document_upload import (
    UploadTooLarge,
    UploadValidationError,
    create_document,
    create_document_version,
)
from knowledgehub.services.permissions import WorkspacePermission

router = APIRouter()


def _storage(request: Request) -> DocumentStorage:
    return cast(DocumentStorage, request.app.state.document_storage)


def _validation_http_error(error: UploadValidationError) -> HTTPException:
    if isinstance(error, UploadTooLarge):
        return HTTPException(status_code=413, detail="upload_too_large")
    detail = str(error)
    if detail == "unsupported_file_type":
        return HTTPException(status_code=415, detail=detail)
    return HTTPException(status_code=400, detail=detail)


@router.post(
    "/workspaces/{workspace_id}/documents",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    workspace_id: UUID,
    file: Annotated[UploadFile, File(...)],
    title: Annotated[str, Form(min_length=1, max_length=255)],
    access: Annotated[
        WorkspaceAccess,
        Depends(require_workspace_permission(WorkspacePermission.UPLOAD_DOCUMENT)),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    request: Request,
    description: Annotated[str | None, Form(max_length=10000)] = None,
) -> DocumentUploadResponse:
    if access.workspace.id != workspace_id:
        raise HTTPException(404, detail="workspace_not_found")
    try:
        document, version = await create_document(
            session,
            _storage(request),
            workspace_id=access.workspace.id,
            organization_id=access.workspace.organization_id,
            user_id=access.organization_membership.user_id,
            title=title,
            description=description,
            upload=file,
            max_size_bytes=request.app.state.settings.document_max_upload_size_bytes,
        )
    except UploadValidationError as error:
        raise _validation_http_error(error) from None
    return DocumentUploadResponse(
        document_id=document.id,
        workspace_id=document.workspace_id,
        title=document.title,
        version=DocumentVersionResponse(
            id=version.id,
            version_number=version.version_number,
            original_filename=version.original_filename,
            media_type=version.media_type,
            size_bytes=version.size_bytes,
            checksum_sha256=version.checksum_sha256,
            status=version.status,
            created_at=version.created_at,
        ),
    )


@router.post(
    "/documents/{document_id}/versions",
    response_model=DocumentVersionUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document_version(
    document_id: UUID,
    file: Annotated[UploadFile, File(...)],
    access: Annotated[
        WorkspaceAccess,
        Depends(require_document_workspace_permission(WorkspacePermission.UPLOAD_DOCUMENT)),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    request: Request,
) -> DocumentVersionUploadResponse:
    document = await session.get(Document, document_id)
    if document is None or document.workspace_id != access.workspace.id:
        raise HTTPException(404, detail="document_not_found")
    try:
        version = await create_document_version(
            session,
            _storage(request),
            document=document,
            user_id=access.organization_membership.user_id,
            upload=file,
            max_size_bytes=request.app.state.settings.document_max_upload_size_bytes,
        )
    except UploadValidationError as error:
        raise _validation_http_error(error) from None
    return _version_response(document, version)


def _version_response(
    document: Document, version: DocumentVersion
) -> DocumentVersionUploadResponse:
    return DocumentVersionUploadResponse(
        document_id=document.id,
        workspace_id=document.workspace_id,
        title=document.title,
        version=DocumentVersionResponse(
            id=version.id,
            version_number=version.version_number,
            original_filename=version.original_filename,
            media_type=version.media_type,
            size_bytes=version.size_bytes,
            checksum_sha256=version.checksum_sha256,
            status=version.status,
            created_at=version.created_at,
        ),
    )
