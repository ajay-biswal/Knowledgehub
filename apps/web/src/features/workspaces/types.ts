export interface Organization {
  id: string;
  name: string;
  slug: string;
  is_active: boolean;
  created_at: string;
}

export interface Workspace {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  created_at: string;
}

export interface CreateOrganizationInput {
  name: string;
  slug: string;
}

export interface CreateWorkspaceInput {
  name: string;
  slug: string;
}
