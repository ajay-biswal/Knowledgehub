export interface DocumentVersion {
  id: string;
  version_number: number;
  original_filename: string;
  media_type: string;
  size_bytes: number;
  checksum_sha256: string;
  status: string;
  created_at: string;
}

export interface WorkspaceDocument {
  document_id: string;
  workspace_id: string;
  title: string;
  description: string | null;
  created_at: string;
  latest_version: DocumentVersion | null;
}
