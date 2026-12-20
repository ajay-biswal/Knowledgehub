import { useCallback, useEffect, useState, type FormEvent } from "react";
import { createOrganization, createWorkspace, listOrganizations, listWorkspaces } from "../workspace.service";
import type { Organization, Workspace } from "../types";
import type { AuthUser } from "../../auth/types";

interface DashboardPageProps {
  user: AuthUser;
  onSignOut: () => void;
  signOutError: string | null;
  onOpenWorkspace: (workspace: Workspace) => void;
}

function toSlug(value: string): string {
  return value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

export function DashboardPage({ user, onSignOut, signOutError, onOpenWorkspace }: DashboardPageProps) {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [selectedOrganizationId, setSelectedOrganizationId] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
  const [showOrganizationForm, setShowOrganizationForm] = useState(false);
  const [showWorkspaceForm, setShowWorkspaceForm] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadOrganizations = useCallback(async () => {
    setError(null);
    try {
      const items = await listOrganizations();
      setOrganizations(items);
      const activeId = items.some((item) => item.id === selectedOrganizationId)
        ? selectedOrganizationId
        : items[0]?.id ?? "";
      setSelectedOrganizationId(activeId);
      if (activeId) setWorkspaces(await listWorkspaces(activeId));
      else setWorkspaces([]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to load your organizations.");
    } finally {
      setIsLoading(false);
    }
  }, [selectedOrganizationId]);

  useEffect(() => {
    void loadOrganizations();
  }, [loadOrganizations]);

  async function handleOrganizationSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = organizationName.trim();
    if (!name) return;
    setIsSaving(true);
    setError(null);
    try {
      const organization = await createOrganization({ name, slug: toSlug(name) });
      setOrganizationName("");
      setShowOrganizationForm(false);
      setOrganizations((current) => [...current, organization]);
      setSelectedOrganizationId(organization.id);
      setWorkspaces([]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to create organization.");
    } finally {
      setIsSaving(false);
    }
  }

  async function handleWorkspaceSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = workspaceName.trim();
    if (!name || !selectedOrganizationId) return;
    setIsSaving(true);
    setError(null);
    try {
      const workspace = await createWorkspace(selectedOrganizationId, {
        name,
        slug: toSlug(name),
      });
      setWorkspaces((current) => [...current, workspace]);
      setWorkspaceName("");
      setShowWorkspaceForm(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to create workspace.");
    } finally {
      setIsSaving(false);
    }
  }

  async function handleOrganizationChange(organizationId: string) {
    setSelectedOrganizationId(organizationId);
    setIsLoading(true);
    setError(null);
    try {
      setWorkspaces(await listWorkspaces(organizationId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to load workspaces.");
      setWorkspaces([]);
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-violet-600 text-sm font-semibold text-white">K</div>
            <span className="text-lg font-semibold text-slate-900">KnowledgeHub</span>
          </div>
          <div className="flex items-center gap-4">
            <span className="hidden text-sm text-slate-600 sm:inline">{user.display_name}</span>
            <button onClick={onSignOut} className="rounded-md border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">Sign out</button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 py-10">
        <div className="mb-8">
          <p className="text-sm font-medium text-violet-600">Overview</p>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-slate-900">Welcome, {user.display_name}</h1>
          <p className="mt-2 text-sm text-slate-500">Organize your knowledge across organizations and workspaces.</p>
        </div>

        {(error || signOutError) && <p role="alert" className="mb-6 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error ?? signOutError}</p>}

        <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Organizations</h2>
              <p className="mt-1 text-sm text-slate-500">Your teams and their knowledge workspaces.</p>
            </div>
            <button onClick={() => setShowOrganizationForm((value) => !value)} className="rounded-md bg-violet-600 px-4 py-2 text-sm font-medium text-white hover:bg-violet-700">Create organization</button>
          </div>

          {showOrganizationForm && (
            <form onSubmit={handleOrganizationSubmit} className="mt-5 flex flex-col gap-3 rounded-lg bg-slate-50 p-4 sm:flex-row">
              <input autoFocus value={organizationName} onChange={(event) => setOrganizationName(event.target.value)} placeholder="Organization name" maxLength={160} required className="h-10 min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-3 text-sm outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-100" />
              <button disabled={isSaving} className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{isSaving ? "Creating..." : "Create"}</button>
            </form>
          )}

          {isLoading ? (
            <p className="py-12 text-center text-sm text-slate-500" role="status">Loading organizations...</p>
          ) : organizations.length === 0 ? (
            <div className="mt-6 rounded-lg border border-dashed border-slate-300 px-6 py-12 text-center">
              <h3 className="text-sm font-semibold text-slate-900">Create your first organization</h3>
              <p className="mx-auto mt-2 max-w-md text-sm text-slate-500">Organizations keep your teams, workspaces and knowledge resources separated.</p>
              <button onClick={() => setShowOrganizationForm(true)} className="mt-4 text-sm font-semibold text-violet-700 hover:text-violet-800">Get started</button>
            </div>
          ) : (
            <div className="mt-6">
              <label htmlFor="organization" className="mb-2 block text-xs font-medium uppercase tracking-wide text-slate-500">Selected organization</label>
              <select id="organization" value={selectedOrganizationId} onChange={(event) => void handleOrganizationChange(event.target.value)} className="h-10 w-full max-w-md rounded-md border border-slate-300 bg-white px-3 text-sm text-slate-800 outline-none focus:border-violet-500">
                {organizations.map((organization) => <option key={organization.id} value={organization.id}>{organization.name}</option>)}
              </select>

              <div className="mt-8 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">Workspaces</h3>
                  <p className="mt-1 text-sm text-slate-500">Knowledge areas inside this organization.</p>
                </div>
                <button onClick={() => setShowWorkspaceForm((value) => !value)} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">New workspace</button>
              </div>

              {showWorkspaceForm && (
                <form onSubmit={handleWorkspaceSubmit} className="mt-4 flex flex-col gap-3 rounded-lg bg-slate-50 p-4 sm:flex-row">
                  <input autoFocus value={workspaceName} onChange={(event) => setWorkspaceName(event.target.value)} placeholder="Workspace name" maxLength={160} required className="h-10 min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-3 text-sm outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-100" />
                  <button disabled={isSaving} className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{isSaving ? "Creating..." : "Create"}</button>
                </form>
              )}

              {workspaces.length === 0 ? (
                <div className="mt-4 rounded-lg border border-dashed border-slate-300 px-5 py-8 text-center">
                  <p className="text-sm text-slate-500">No workspaces yet. Create one to start organizing knowledge.</p>
                </div>
              ) : (
                <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {workspaces.map((workspace) => (
                    <button type="button" key={workspace.id} onClick={() => onOpenWorkspace(workspace)} className="rounded-lg border border-slate-200 p-4 text-left transition hover:border-violet-300 hover:bg-slate-50">
                      <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-violet-50 text-sm font-semibold text-violet-700">W</div>
                      <h4 className="mt-3 font-medium text-slate-900">{workspace.name}</h4>
                      <p className="mt-1 text-xs text-slate-500">{workspace.slug}</p>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
