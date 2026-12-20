"""RBAC policy matrix coverage."""

import pytest
from types import SimpleNamespace

from knowledgehub.api.dependencies.auth import WorkspaceAccess, _effective_workspace_role

from knowledgehub.services.permissions import (
    OrganizationPermission,
    WorkspacePermission,
    has_organization_permission,
    has_workspace_permission,
    may_manage_workspace_members,
)

KEY = "local-test-signing-key-which-is-long-enough-32"


@pytest.mark.parametrize(
    ("role", "permission", "allowed"),
    [
        ("owner", OrganizationPermission.MANAGE_MEMBERS, True),
        ("admin", OrganizationPermission.CREATE_WORKSPACE, True),
        ("member", OrganizationPermission.READ, True),
        ("member", OrganizationPermission.MANAGE_MEMBERS, False),
        ("admin", OrganizationPermission.READ, True),
        ("unknown", OrganizationPermission.READ, False),
    ],
)
def test_organization_role_permissions(role, permission, allowed) -> None:
    assert has_organization_permission(role, permission) is allowed


@pytest.mark.parametrize(
    ("role", "permission", "allowed"),
    [
        ("admin", WorkspacePermission.MANAGE_MEMBERS, True),
        ("editor", WorkspacePermission.READ, True),
        ("editor", WorkspacePermission.UPLOAD_DOCUMENT, True),
        ("editor", WorkspacePermission.MANAGE_MEMBERS, False),
        ("viewer", WorkspacePermission.READ, True),
        ("viewer", WorkspacePermission.UPLOAD_DOCUMENT, False),
        ("viewer", WorkspacePermission.MANAGE_MEMBERS, False),
    ],
)
def test_workspace_role_permissions(role, permission, allowed) -> None:
    assert has_workspace_permission(role, permission) is allowed


def test_workspace_admin_cannot_grant_admin_and_member_cannot_manage_members() -> None:
    assert may_manage_workspace_members("member", "admin", "viewer")
    assert not may_manage_workspace_members("member", "admin", "admin")
    assert may_manage_workspace_members("admin", None, "admin")
    assert not may_manage_workspace_members("member", "editor", "viewer")


@pytest.mark.parametrize(
    ("organization_role", "workspace_role", "expected"),
    [
        ("owner", None, "admin"),
        ("admin", None, "admin"),
        ("member", None, None),
        ("member", "editor", "editor"),
        ("owner", "viewer", "viewer"),
    ],
)
def test_effective_workspace_role(
    organization_role: str,
    workspace_role: str | None,
    expected: str | None,
) -> None:
    access = WorkspaceAccess(
        workspace=SimpleNamespace(),
        organization_membership=SimpleNamespace(role=organization_role),
        workspace_membership=(
            SimpleNamespace(role=workspace_role) if workspace_role is not None else None
        ),
    )
    assert _effective_workspace_role(access) == expected
