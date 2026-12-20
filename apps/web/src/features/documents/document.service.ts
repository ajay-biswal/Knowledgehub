import { apiRequest } from "../../lib/api-client";
import type { WorkspaceDocument } from "./types";

export function listDocuments(workspaceId: string): Promise<WorkspaceDocument[]> {
  return apiRequest<WorkspaceDocument[]>(`/workspaces/${workspaceId}/documents`);
}

export function uploadDocument(
  workspaceId: string,
  file: File,
  title: string,
  description?: string,
): Promise<unknown> {
  const body = new FormData();
  body.append("file", file);
  body.append("title", title);
  if (description?.trim()) body.append("description", description.trim());

  return apiRequest(
    `/workspaces/${workspaceId}/documents`,
    { method: "POST", body },
  );
}
