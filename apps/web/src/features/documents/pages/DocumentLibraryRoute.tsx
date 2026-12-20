import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { DocumentLibraryPage } from "./DocumentLibraryPage";
import { getWorkspace } from "../../workspaces/workspace.service";
import type { Workspace } from "../../workspaces/types";

interface DocumentLibraryRouteProps {
  onBack: () => void;
}

export function DocumentLibraryRoute({ onBack }: DocumentLibraryRouteProps) {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!workspaceId) return;
    let active = true;
    void getWorkspace(workspaceId).then((item) => {
      if (active) setWorkspace(item);
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : "Unable to load workspace.");
    });
    return () => { active = false; };
  }, [workspaceId]);

  if (error) return <main className="mx-auto max-w-3xl px-6 py-16"><p role="alert" className="text-sm text-red-700">{error}</p><button onClick={onBack} className="mt-4 text-sm font-medium text-violet-700">Back to workspaces</button></main>;
  if (!workspaceId || !workspace) return <main className="flex min-h-screen items-center justify-center bg-slate-50"><p role="status" className="text-sm text-slate-500">Loading workspace...</p></main>;

  return <DocumentLibraryPage workspaceId={workspace.id} workspaceName={workspace.name} onBack={onBack} />;
}
