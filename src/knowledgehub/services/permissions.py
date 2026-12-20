"""Central organization/workspace RBAC policy matrix."""

from enum import StrEnum


class OrganizationPermission(StrEnum):
    READ = "organization:read"
    MANAGE_MEMBERS = "organization:manage_members"
    CREATE_WORKSPACE = "workspace:create"
    LIST_WORKSPACES = "workspace:list"
    MANAGE_WORKSPACE_MEMBERS = "workspace:manage_members"


class WorkspacePermission(StrEnum):
    READ = "workspace:read"
    MANAGE_MEMBERS = "workspace:manage_members"
    UPLOAD_DOCUMENT = "document:upload"


ORGANIZATION_ROLE_PERMISSIONS: dict[str, frozenset[OrganizationPermission]] = {
    "owner": frozenset(OrganizationPermission),
    "admin": frozenset(
        {
            OrganizationPermission.READ,
            OrganizationPermission.MANAGE_MEMBERS,
            OrganizationPermission.CREATE_WORKSPACE,
            OrganizationPermission.LIST_WORKSPACES,
            OrganizationPermission.MANAGE_WORKSPACE_MEMBERS,
        }
    ),
    "member": frozenset({OrganizationPermission.READ, OrganizationPermission.LIST_WORKSPACES}),
}

WORKSPACE_ROLE_PERMISSIONS: dict[str, frozenset[WorkspacePermission]] = {
    "admin": frozenset(WorkspacePermission),
    "editor": frozenset({WorkspacePermission.READ, WorkspacePermission.UPLOAD_DOCUMENT}),
    "viewer": frozenset({WorkspacePermission.READ}),
}


def has_organization_permission(role: str, permission: OrganizationPermission) -> bool:
    return permission in ORGANIZATION_ROLE_PERMISSIONS.get(role, frozenset())


def has_workspace_permission(role: str, permission: WorkspacePermission) -> bool:
    return permission in WORKSPACE_ROLE_PERMISSIONS.get(role, frozenset())


def may_manage_workspace_members(
    organization_role: str,
    workspace_role: str | None,
    requested_role: str,
) -> bool:
    """Org owners/admins manage all workspace roles; workspace admins cannot grant admin."""
    if organization_role == "owner":
        return True
    if organization_role == "admin":
        return True
    return workspace_role == "admin" and requested_role != "admin"
