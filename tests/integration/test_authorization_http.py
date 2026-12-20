"""Real HTTP organization/workspace RBAC checks against isolated PostgreSQL."""

import asyncio
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import set_inactive_organization, set_inactive_user

pytestmark = pytest.mark.http_integration

PASSWORD = "a-secure-test-password-123"


def _user(client: TestClient) -> tuple[str, str, dict[str, str]]:
    email = f"{uuid4().hex}@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "display_name": "RBAC User", "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return (
        email,
        response.json()["user"]["id"],
        {"Authorization": f"Bearer {response.json()['access_token']}"},
    )


def _organization(client: TestClient, headers: dict[str, str], suffix: str) -> str:
    response = client.post(
        "/api/v1/organizations",
        headers=headers,
        json={"name": f"Organization {suffix}", "slug": f"org-{suffix}-{uuid4().hex}"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _workspace(client: TestClient, headers: dict[str, str], organization_id: str) -> str:
    response = client.post(
        f"/api/v1/workspaces/organizations/{organization_id}",
        headers=headers,
        json={"name": "Test workspace", "slug": f"workspace-{uuid4().hex}"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _add_org_member(
    client: TestClient,
    headers: dict[str, str],
    organization_id: str,
    user_id: str,
    role: str = "member",
) -> None:
    response = client.post(
        f"/api/v1/organizations/{organization_id}/members",
        headers=headers,
        json={"user_id": user_id, "role": role},
    )
    assert response.status_code == 201, response.text


def test_membership_idor_and_cross_organization_workspace_access(http_client: TestClient) -> None:
    _, user_a_id, user_a = _user(http_client)
    _, user_b_id, user_b = _user(http_client)
    org_a = _organization(http_client, user_a, "a")
    org_b = _organization(http_client, user_b, "b")
    workspace_a = _workspace(http_client, user_a, org_a)

    assert http_client.get(f"/api/v1/organizations/{org_a}", headers=user_a).status_code == 200
    denied_org = http_client.get(f"/api/v1/organizations/{org_b}", headers=user_a)
    assert denied_org.status_code == 404
    assert denied_org.json() == {"detail": "organization_not_found"}
    assert http_client.get(f"/api/v1/workspaces/{workspace_a}", headers=user_b).status_code == 404
    assert http_client.get(f"/api/v1/workspaces/{uuid4()}", headers=user_a).status_code == 404
    assert http_client.get(f"/api/v1/organizations/{uuid4()}", headers=user_a).status_code == 404
    assert user_a_id != user_b_id


def test_member_admin_roles_and_owner_escalation(http_client: TestClient) -> None:
    _, owner_id, owner = _user(http_client)
    _, member_id, member = _user(http_client)
    _, third_id, third = _user(http_client)
    org_id = _organization(http_client, owner, "roles")
    _add_org_member(http_client, owner, org_id, member_id)
    _add_org_member(http_client, owner, org_id, third_id)

    denied = http_client.post(
        f"/api/v1/organizations/{org_id}/members",
        headers=member,
        json={"user_id": owner_id, "role": "admin"},
    )
    assert denied.status_code == 403

    promoted = http_client.patch(
        f"/api/v1/organizations/{org_id}/members/{member_id}",
        headers=owner,
        json={"role": "admin"},
    )
    assert promoted.status_code == 200
    workspace = _workspace(http_client, member, org_id)
    assert workspace

    escalation = http_client.patch(
        f"/api/v1/organizations/{org_id}/members/{third_id}",
        headers=member,
        json={"role": "owner"},
    )
    assert escalation.status_code == 403


def test_workspace_viewer_cannot_manage_members_and_admin_can(http_client: TestClient) -> None:
    _, owner_id, owner = _user(http_client)
    _, viewer_id, viewer = _user(http_client)
    _, target_id, _target = _user(http_client)
    _, manager_id, manager = _user(http_client)
    org_id = _organization(http_client, owner, "workspace-roles")
    _add_org_member(http_client, owner, org_id, viewer_id)
    _add_org_member(http_client, owner, org_id, target_id)
    _add_org_member(http_client, owner, org_id, manager_id)
    workspace_id = _workspace(http_client, owner, org_id)

    viewer_join = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner,
        json={"user_id": viewer_id, "role": "viewer"},
    )
    assert viewer_join.status_code == 201
    denied = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=viewer,
        json={"user_id": target_id, "role": "viewer"},
    )
    assert denied.status_code == 403

    admin_join = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner,
        json={"user_id": manager_id, "role": "admin"},
    )
    assert admin_join.status_code == 201
    admin_adds_viewer = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=manager,
        json={"user_id": target_id, "role": "viewer"},
    )
    assert admin_adds_viewer.status_code == 201
    escalation = http_client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=manager,
        json={"user_id": target_id, "role": "admin"},
    )
    assert escalation.status_code == 403
    assert owner_id != viewer_id


def test_inactive_user_and_inactive_organization_are_denied(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, user_id, user = _user(http_client)
    org_id = _organization(http_client, user, "inactive")
    asyncio.run(set_inactive_organization(pg_session_factory, org_id))
    inactive_org = http_client.get(f"/api/v1/organizations/{org_id}", headers=user)
    assert inactive_org.status_code == 404
    assert (
        http_client.get(f"/api/v1/workspaces/organizations/{org_id}", headers=user).status_code
        == 404
    )

    asyncio.run(set_inactive_user(pg_session_factory, user_id))
    inactive_user = http_client.get(f"/api/v1/organizations/{org_id}", headers=user)
    assert inactive_user.status_code == 401
