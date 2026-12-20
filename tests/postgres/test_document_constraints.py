"""Document tenant and checksum constraints on migrated PostgreSQL schema."""

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.models import (
    Document,
    DocumentVersion,
    Organization,
    OrganizationMember,
    User,
    Workspace,
)

pytestmark = pytest.mark.postgres


async def test_migrated_document_constraints_reject_tenant_mismatch_and_bad_digest(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org_a = Organization(name="Documents A", slug="documents-a")
    org_b = Organization(name="Documents B", slug="documents-b")
    user_a = User(email="documents-a@example.com", display_name="A", is_active=True)
    user_b = User(email="documents-b@example.com", display_name="B", is_active=True)

    async with pg_session_factory() as session:
        session.add_all([org_a, org_b, user_a, user_b])
        await session.flush()
        workspace_a = Workspace(organization_id=org_a.id, name="A", slug="a")
        workspace_b = Workspace(organization_id=org_b.id, name="B", slug="b")
        session.add_all([workspace_a, workspace_b])
        session.add_all(
            [
                OrganizationMember(organization_id=org_a.id, user_id=user_a.id, role="member"),
                OrganizationMember(organization_id=org_b.id, user_id=user_b.id, role="member"),
            ]
        )
        await session.flush()
        document = Document(
            organization_id=org_a.id,
            workspace_id=workspace_a.id,
            created_by_user_id=user_a.id,
            title="A document",
        )
        session.add(document)
        await session.flush()

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    Document(
                        organization_id=org_a.id,
                        workspace_id=workspace_b.id,
                        created_by_user_id=user_a.id,
                        title="Cross-tenant workspace",
                    )
                )
                await session.flush()

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    DocumentVersion(
                        organization_id=org_a.id,
                        document_id=document.id,
                        uploaded_by_user_id=user_b.id,
                        version_number=1,
                        original_filename="non-member-uploader.pdf",
                        storage_key="wrong-uploader/file",
                        media_type="application/pdf",
                        size_bytes=4,
                        checksum_sha256="b" * 64,
                        status="uploaded",
                    )
                )
                await session.flush()

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    DocumentVersion(
                        organization_id=org_b.id,
                        document_id=document.id,
                        uploaded_by_user_id=user_b.id,
                        version_number=1,
                        original_filename="wrong-tenant.pdf",
                        storage_key="wrong-tenant/file",
                        media_type="application/pdf",
                        size_bytes=4,
                        checksum_sha256="a" * 64,
                        status="uploaded",
                    )
                )
                await session.flush()

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await session.execute(
                    insert(DocumentVersion).values(
                        organization_id=org_a.id,
                        document_id=document.id,
                        uploaded_by_user_id=user_a.id,
                        version_number=1,
                        original_filename="bad-digest.pdf",
                        storage_key="tenant/bad-digest",
                        media_type="application/pdf",
                        size_bytes=4,
                        checksum_sha256="g" * 64,
                        status="uploaded",
                    )
                )
