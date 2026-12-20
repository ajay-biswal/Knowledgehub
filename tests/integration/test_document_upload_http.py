"""HTTP document upload tests against the disposable PostgreSQL schema."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.models import Document, DocumentVersion, OutboxEvent
from knowledgehub.services import document_upload

from .conftest import set_inactive_user
from .test_authorization_http import _add_org_member, _organization, _user, _workspace

pytestmark = pytest.mark.http_integration


def _multipart(content: bytes, filename: str = "notes.txt") -> dict[str, tuple[str, bytes, str]]:
    return {"file": (filename, content, "application/octet-stream")}


def _setup_workspace(client: TestClient) -> tuple[str, str, dict[str, str]]:
    _, owner_id, owner = _user(client)
    organization_id = _organization(client, owner, "upload-" + uuid4().hex[:8])
    workspace_id = _workspace(client, owner, organization_id)
    membership = client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner,
        json={"user_id": owner_id, "role": "admin"},
    )
    assert membership.status_code == 201, membership.text
    return workspace_id, owner_id, owner


def test_create_document_then_upload_additional_version(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, _owner_id, owner = _setup_workspace(http_client)
    response = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        headers=owner,
        data={"title": "Release notes", "description": "Initial upload"},
        files=_multipart(b"version one\n"),
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["workspace_id"] == workspace_id
    assert payload["title"] == "Release notes"
    assert payload["version"]["version_number"] == 1
    assert payload["version"]["media_type"] == "text/plain"
    assert len(payload["version"]["checksum_sha256"]) == 64
    assert "storage_key" not in payload["version"]

    second = http_client.post(
        f"/api/v1/documents/{payload['document_id']}/versions",
        headers=owner,
        files=_multipart(b"version two\n", "notes.md"),
    )
    assert second.status_code == 201, second.text
    assert second.json()["version"]["version_number"] == 2

    async def verify() -> None:
        async with pg_session_factory() as session:
            rows = await session.scalars(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == payload["document_id"])
                .order_by(DocumentVersion.version_number)
            )
            versions = list(rows)
            assert [version.version_number for version in versions] == [1, 2]
            assert versions[0].storage_key != versions[1].storage_key
            doc = await session.get(Document, payload["document_id"])
            assert doc is not None and doc.title == "Release notes"
            outbox_rows = list(
                await session.scalars(
                    select(OutboxEvent)
                    .where(OutboxEvent.aggregate_id == doc.id)
                    .order_by(OutboxEvent.created_at, OutboxEvent.event_id)
                )
            )
            assert len(outbox_rows) == 2
            assert [row.event_type for row in outbox_rows] == [
                "document.uploaded",
                "document.uploaded",
            ]
            assert {row.payload["payload"]["version_number"] for row in outbox_rows} == {1, 2}
            assert all(row.partition_key == str(doc.id) for row in outbox_rows)

    asyncio.run(verify())


def test_upload_validation_auth_and_workspace_roles(http_client: TestClient) -> None:
    workspace_id, _owner_id, owner = _setup_workspace(http_client)
    assert (
        http_client.post(
            f"/api/v1/workspaces/{workspace_id}/documents",
            data={"title": "No auth"},
            files=_multipart(b"hello"),
        ).status_code
        == 401
    )

    for filename, content, expected in [
        ("unsafe.bin", b"hello", 415),
        ("empty.txt", b"", 400),
        ("broken.pdf", b"nope", 400),
        ("large.txt", b"x" * 1025, 413),
    ]:
        response = http_client.post(
            f"/api/v1/workspaces/{workspace_id}/documents",
            headers=owner,
            data={"title": "Must fail"},
            files=_multipart(content, filename),
        )
        assert response.status_code == expected, response.text

    _, viewer_id, viewer = _user(http_client)
    org_id = http_client.get(f"/api/v1/workspaces/{workspace_id}", headers=owner).json()[
        "organization_id"
    ]
    _add_org_member(http_client, owner, org_id, viewer_id)
    joined = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner,
        json={"user_id": viewer_id, "role": "viewer"},
    )
    assert joined.status_code == 201, joined.text
    denied = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        headers=viewer,
        data={"title": "Denied"},
        files=_multipart(b"no write"),
    )
    assert denied.status_code == 403


def test_inactive_user_cannot_upload(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, owner_id, owner = _setup_workspace(http_client)
    asyncio.run(set_inactive_user(pg_session_factory, owner_id))
    denied = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        headers=owner,
        data={"title": "Inactive"},
        files=_multipart(b"blocked"),
    )
    assert denied.status_code == 401


def test_cross_tenant_document_version_is_hidden(http_client: TestClient) -> None:
    workspace_a, _user_a_id, user_a = _setup_workspace(http_client)
    workspace_b, _user_b_id, user_b = _setup_workspace(http_client)
    created = http_client.post(
        f"/api/v1/workspaces/{workspace_b}/documents",
        headers=user_b,
        data={"title": "Private"},
        files=_multipart(b"private"),
    )
    assert created.status_code == 201, created.text
    denied = http_client.post(
        f"/api/v1/documents/{created.json()['document_id']}/versions",
        headers=user_a,
        files=_multipart(b"attempt"),
    )
    assert denied.status_code == 404
    assert denied.json() == {"detail": "document_not_found"}
    assert workspace_a != workspace_b


def test_concurrent_version_uploads_get_distinct_numbers(http_client: TestClient) -> None:
    workspace_id, _owner_id, owner = _setup_workspace(http_client)
    created = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        headers=owner,
        data={"title": "Concurrent"},
        files=_multipart(b"first"),
    )
    assert created.status_code == 201, created.text
    document_id = created.json()["document_id"]

    def upload(content: bytes):
        return http_client.post(
            f"/api/v1/documents/{document_id}/versions",
            headers=owner,
            files=_multipart(content),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(upload, [b"second", b"third"]))
    assert [response.status_code for response in responses] == [201, 201]
    assert sorted(response.json()["version"]["version_number"] for response in responses) == [2, 3]


def test_database_failure_cleans_new_file(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, _owner_id, owner = _setup_workspace(http_client)

    async def count_outbox() -> int:
        async with pg_session_factory() as session:
            return len(list(await session.scalars(select(OutboxEvent.id))))

    outbox_count_before = asyncio.run(count_outbox())

    @asynccontextmanager
    async def fail_commit(session):
        try:
            yield
            raise RuntimeError("simulated commit failure")
        finally:
            await session.rollback()

    monkeypatch.setattr(document_upload, "commit_on_success", fail_commit)
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        http_client.post(
            f"/api/v1/workspaces/{workspace_id}/documents",
            headers=owner,
            data={"title": "Rolled back"},
            files=_multipart(b"stored then rolled back"),
        )
    storage_root = http_client.app.state.settings.document_storage_root
    assert not [path for path in storage_root.rglob("*") if path.is_file()]

    async def verify_absent() -> None:
        async with pg_session_factory() as session:
            assert (
                await session.scalar(select(Document).where(Document.title == "Rolled back"))
                is None
            )
            assert len(list(await session.scalars(select(OutboxEvent.id)))) == outbox_count_before

    asyncio.run(verify_absent())
