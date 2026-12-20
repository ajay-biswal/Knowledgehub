"""RBAC policy matrix coverage."""

import pytest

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
