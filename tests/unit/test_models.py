"""Tenant model behavior and database constraint tests."""

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from knowledgehub.infrastructure.database import Base
from knowledgehub.models import (
    Document,
    DocumentVersion,
    Organization,
    OrganizationMember,
    User,
    Workspace,
    WorkspaceMember,
)


@pytest.fixture
def db_session() -> Iterator[Session]:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        engine.dispose()


def _organization(slug: str = "acme") -> Organization:
    return Organization(name=slug.title(), slug=slug)


def _user(email: str = "jane@example.com") -> User:
    return User(email=email, display_name="Jane Example")


def _assert_integrity_error(session: Session, instance: object) -> None:
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(instance)
            session.flush()


def test_uuid_timestamps_and_model_registration(db_session: Session) -> None:
    user = _user()
    db_session.add(user)
    db_session.flush()

    assert isinstance(user.id, UUID)
    assert user.is_active is True
    assert user.created_at is not None
    assert user.updated_at is not None
    assert set(Base.metadata.tables) == {
        "users",
        "organizations",
        "organization_members",
        "workspaces",
        "workspace_members",
        "refresh_tokens",
        "documents",
        "document_versions",
        "outbox_events",
        "processed_events",
    }


def test_user_can_belong_to_multiple_organizations_and_workspaces(db_session: Session) -> None:
    user = _user()
    first_org, second_org = _organization("first"), _organization("second")
    db_session.add_all([user, first_org, second_org])
    db_session.flush()

    first_workspace = Workspace(organization=first_org, name="Research", slug="shared")
    second_workspace = Workspace(organization=second_org, name="Research", slug="shared")
    db_session.add_all([first_workspace, second_workspace])
    db_session.flush()
    db_session.add_all(
        [
            OrganizationMember(organization=first_org, user=user, role="owner"),
            OrganizationMember(organization=second_org, user=user, role="member"),
        ]
    )
    db_session.flush()
    first_membership = WorkspaceMember(
        workspace_id=first_workspace.id,
        organization_id=first_org.id,
        user_id=user.id,
        role="editor",
    )
    db_session.add(first_membership)
    db_session.flush()

    assert len(user.organization_memberships) == 2
    assert len(first_org.workspaces) == 1
    assert first_membership.workspace.organization is first_org
    assert first_membership.organization_membership.role == "owner"


def test_unique_email_and_organization_slug(db_session: Session) -> None:
    db_session.add_all([_user(), _organization()])
    db_session.flush()

    _assert_integrity_error(db_session, _user())
    _assert_integrity_error(db_session, _organization())


def test_workspace_slug_is_unique_only_within_organization(db_session: Session) -> None:
    first_org, second_org = _organization("first"), _organization("second")
    db_session.add_all([first_org, second_org])
    db_session.flush()
    db_session.add_all(
        [
            Workspace(organization=first_org, name="One", slug="shared"),
            Workspace(organization=second_org, name="Two", slug="shared"),
        ]
    )
    db_session.flush()
    _assert_integrity_error(
        db_session,
        Workspace(organization_id=first_org.id, name="Duplicate", slug="shared"),
    )


def test_membership_uniqueness_and_role_checks(db_session: Session) -> None:
    organization, user = _organization(), _user()
    db_session.add_all([organization, user])
    db_session.flush()
    org_member = OrganizationMember(organization=organization, user=user, role="admin")
    workspace = Workspace(organization=organization, name="Main", slug="main")
    db_session.add_all([org_member, workspace])
    db_session.flush()
    db_session.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            organization_id=organization.id,
            user_id=user.id,
            role="viewer",
        )
    )
    db_session.flush()

    _assert_integrity_error(
        db_session,
        OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role="member",
        ),
    )
    _assert_integrity_error(
        db_session,
        WorkspaceMember(
            workspace_id=workspace.id,
            organization_id=organization.id,
            user_id=user.id,
            role="editor",
        ),
    )
    _assert_integrity_error(
        db_session,
        OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role="guest",
        ),
    )
    _assert_integrity_error(
        db_session,
        WorkspaceMember(
            workspace_id=workspace.id,
            organization_id=organization.id,
            user_id=uuid4(),
            role="owner",
        ),
    )


def test_workspace_membership_requires_same_organization_membership(
    db_session: Session,
) -> None:
    first_org, second_org, user = _organization("first"), _organization("second"), _user()
    db_session.add_all([first_org, second_org, user])
    db_session.flush()
    workspace = Workspace(organization=second_org, name="Private", slug="private")
    db_session.add_all(
        [
            OrganizationMember(organization=first_org, user=user, role="member"),
            workspace,
        ]
    )
    db_session.flush()

    _assert_integrity_error(
        db_session,
        WorkspaceMember(
            workspace_id=workspace.id,
            organization_id=second_org.id,
            user_id=user.id,
            role="viewer",
        ),
    )


def test_timestamps_update_and_foreign_keys_restrict_deletes(db_session: Session) -> None:
    organization, user = _organization(), _user()
    db_session.add_all([organization, user])
    db_session.flush()
    membership = OrganizationMember(organization=organization, user=user, role="owner")
    db_session.add(membership)
    db_session.flush()

    old_time = datetime(2000, 1, 1, tzinfo=UTC)
    membership.updated_at = old_time
    db_session.flush()
    membership.role = "admin"
    db_session.flush()
    db_session.refresh(membership)
    assert membership.updated_at > old_time.replace(tzinfo=None)

    _assert_integrity_error(
        db_session,
        OrganizationMember(
            organization_id=uuid4(),
            user_id=uuid4(),
            role="member",
        ),
    )
    with pytest.raises(IntegrityError):
        db_session.delete(user)
        db_session.flush()


def _document_context(
    session: Session, org_slug: str = "docs", email: str = "doc-user@example.com"
) -> tuple[Organization, User, Workspace]:
    org = _organization(org_slug)
    user = _user(email)
    workspace = Workspace(organization=org, name="Documents", slug="docs")
    session.add_all([org, user, workspace])
    session.flush()
    session.add(OrganizationMember(organization=org, user=user, role="member"))
    session.flush()
    return org, user, workspace


def _document_version(
    document: Document,
    user: User,
    *,
    version_number: int = 1,
    storage_key: str = "tenant/documents/file-v1",
    status: str = "uploaded",
    checksum: str = "a" * 64,
    size_bytes: int = 10,
) -> DocumentVersion:
    return DocumentVersion(
        organization_id=document.organization_id,
        document_id=document.id,
        uploaded_by_user_id=user.id,
        version_number=version_number,
        original_filename="report.pdf",
        storage_key=storage_key,
        media_type="application/pdf",
        size_bytes=size_bytes,
        checksum_sha256=checksum,
        status=status,
    )


def test_document_and_version_models_use_uuid_and_timezone_timestamps(db_session: Session) -> None:
    org, user, workspace = _document_context(db_session)
    document = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="Quarterly report",
        description="Latest report",
    )
    db_session.add(document)
    db_session.flush()
    version = _document_version(document, user)
    db_session.add(version)
    db_session.flush()

    assert isinstance(document.id, UUID)
    assert isinstance(version.id, UUID)
    assert Document.__table__.c.created_at.type.timezone is True
    assert Document.__table__.c.updated_at.type.timezone is True
    assert DocumentVersion.__table__.c.processed_at.type.timezone is True
    assert document.created_at is not None and document.updated_at is not None
    assert version.created_at is not None and version.updated_at is not None
    assert version.processed_at is None
    assert workspace.documents == [document]
    assert document.versions == [version]


@pytest.mark.parametrize(("version_number", "size_bytes"), [(0, 10), (-1, 10), (1, 0), (1, -1)])
def test_document_version_rejects_nonpositive_number_or_size(
    db_session: Session, version_number: int, size_bytes: int
) -> None:
    org, user, workspace = _document_context(db_session)
    document = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="A document",
    )
    db_session.add(document)
    db_session.flush()
    _assert_integrity_error(
        db_session,
        _document_version(document, user, version_number=version_number, size_bytes=size_bytes),
    )


def test_document_and_version_reject_missing_required_text(db_session: Session) -> None:
    org, user, workspace = _document_context(db_session)
    _assert_integrity_error(
        db_session,
        Document(
            organization_id=org.id,
            workspace_id=workspace.id,
            created_by_user_id=user.id,
            title=None,
        ),
    )
    document = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="Required values",
    )
    db_session.add(document)
    db_session.flush()
    _assert_integrity_error(
        db_session,
        _document_version(document, user, storage_key=""),
    )


@pytest.mark.parametrize("status", ["uploaded", "pending", "processing", "completed", "failed"])
def test_document_version_accepts_each_allowed_status(db_session: Session, status: str) -> None:
    org, user, workspace = _document_context(db_session)
    document = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="A document",
    )
    db_session.add(document)
    db_session.flush()
    version = _document_version(document, user, status=status)
    db_session.add(version)
    db_session.flush()
    assert version.status == status


def test_document_version_rejects_invalid_status_and_checksum(db_session: Session) -> None:
    org, user, workspace = _document_context(db_session)
    document = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="A document",
    )
    db_session.add(document)
    db_session.flush()
    _assert_integrity_error(db_session, _document_version(document, user, status="queued"))
    with pytest.raises(ValueError, match="64-character hexadecimal"):
        _document_version(document, user, checksum="g" * 64)
    with pytest.raises(ValueError, match="64-character hexadecimal"):
        _document_version(document, user, checksum="a" * 63)


def test_document_version_uniqueness_for_version_number_and_storage_key(
    db_session: Session,
) -> None:
    org, user, workspace = _document_context(db_session)
    first = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="First",
    )
    second = Document(
        organization_id=org.id,
        workspace_id=workspace.id,
        created_by_user_id=user.id,
        title="Second",
    )
    db_session.add_all([first, second])
    db_session.flush()
    db_session.add(_document_version(first, user))
    db_session.flush()
    _assert_integrity_error(db_session, _document_version(first, user))
    _assert_integrity_error(
        db_session,
        _document_version(second, user, storage_key="tenant/documents/file-v1"),
    )


def test_document_requires_workspace_and_creator_in_same_organization(
    db_session: Session,
) -> None:
    first_org, first_user, _first_workspace = _document_context(
        db_session, "first", "first@example.com"
    )
    second_org, second_user, second_workspace = _document_context(
        db_session, "second", "second@example.com"
    )
    _assert_integrity_error(
        db_session,
        Document(
            organization_id=first_org.id,
            workspace_id=second_workspace.id,
            created_by_user_id=first_user.id,
            title="Cross-tenant workspace",
        ),
    )
    _assert_integrity_error(
        db_session,
        Document(
            organization_id=first_org.id,
            workspace_id=first_org.workspaces[0].id,
            created_by_user_id=second_user.id,
            title="Non-member creator",
        ),
    )
    assert second_org.id != first_org.id


def test_document_version_requires_document_and_uploader_in_same_organization(
    db_session: Session,
) -> None:
    first_org, first_user, first_workspace = _document_context(
        db_session, "first", "first@example.com"
    )
    second_org, second_user, _second_workspace = _document_context(
        db_session, "second", "second@example.com"
    )
    document = Document(
        organization_id=first_org.id,
        workspace_id=first_workspace.id,
        created_by_user_id=first_user.id,
        title="Owned document",
    )
    db_session.add(document)
    db_session.flush()
    _assert_integrity_error(
        db_session,
        DocumentVersion(
            organization_id=second_org.id,
            document_id=document.id,
            uploaded_by_user_id=second_user.id,
            version_number=1,
            original_filename="foreign.pdf",
            storage_key="other/foreign.pdf",
            media_type="application/pdf",
            size_bytes=5,
            checksum_sha256="b" * 64,
            status="uploaded",
        ),
    )
    _assert_integrity_error(
        db_session,
        DocumentVersion(
            organization_id=first_org.id,
            document_id=document.id,
            uploaded_by_user_id=second_user.id,
            version_number=2,
            original_filename="non-member-uploader.pdf",
            storage_key="first/non-member-uploader",
            media_type="application/pdf",
            size_bytes=5,
            checksum_sha256="c" * 64,
            status="uploaded",
        ),
    )
