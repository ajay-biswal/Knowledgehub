import { apiRequest } from "../../lib/api-client";
import type {
  CreateOrganizationInput,
  CreateWorkspaceInput,
  Organization,
  Workspace,
} from "./types";

export function listOrganizations(): Promise<Organization[]> {
  return apiRequest<Organization[]>("/organizations");
}

export function createOrganization(input: CreateOrganizationInput): Promise<Organization> {
  return apiRequest<Organization>("/organizations", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function listWorkspaces(organizationId: string): Promise<Workspace[]> {
  return apiRequest<Workspace[]>(`/workspaces/organizations/${organizationId}`);
}

export function getWorkspace(workspaceId: string): Promise<Workspace> {
  return apiRequest<Workspace>(`/workspaces/${workspaceId}`);
}

export function createWorkspace(
  organizationId: string,
  input: CreateWorkspaceInput,
): Promise<Workspace> {
  return apiRequest<Workspace>(`/workspaces/organizations/${organizationId}`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}
