import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ArrowLeft, FileText, FileUp, RefreshCw } from "lucide-react";
import { listDocuments, uploadDocument } from "../document.service";
import type { WorkspaceDocument } from "../types";

interface DocumentLibraryPageProps {
  workspaceId: string;
  workspaceName: string;
  onBack: () => void;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function statusClass(status: string): string {
  if (status === "completed") return "bg-emerald-50 text-emerald-700";
  if (status === "failed") return "bg-red-50 text-red-700";
  if (status === "processing" || status === "pending") return "bg-amber-50 text-amber-700";
  return "bg-slate-100 text-slate-600";
}

export function DocumentLibraryPage({ workspaceId, workspaceName, onBack }: DocumentLibraryPageProps) {
  const [documents, setDocuments] = useState<WorkspaceDocument[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isUploading, setIsUploading] = useState(false);
  const [showUpload, setShowUpload] = useState(false);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setError(null);
    try {
      setDocuments(await listDocuments(workspaceId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to load documents.");
    } finally {
      setIsLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function handleUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !title.trim()) return;
    setIsUploading(true);
    setError(null);
    try {
      await uploadDocument(workspaceId, file, title.trim(), description);
      setTitle("");
      setDescription("");
      setFile(null);
      setShowUpload(false);
      const picker = document.getElementById("document-file") as HTMLInputElement | null;
      if (picker) picker.value = "";
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to upload document.");
    } finally {
      setIsUploading(false);
    }
  }

  return (
    <main className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <button onClick={onBack} className="inline-flex items-center gap-2 text-sm font-medium text-slate-600 hover:text-slate-900">
            <ArrowLeft size={16} /> Back to workspaces
          </button>
          <span className="text-lg font-semibold text-slate-900">KnowledgeHub</span>
        </div>
      </header>

      <section className="mx-auto max-w-6xl px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-violet-600">Workspace library</p>
            <h1 className="mt-2 text-2xl font-semibold text-slate-900">{workspaceName}</h1>
            <p className="mt-1 text-sm text-slate-500">Manage the source documents in this workspace.</p>
          </div>
          <button onClick={() => setShowUpload((value) => !value)} className="inline-flex items-center gap-2 rounded-md bg-violet-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-violet-700">
            <FileUp size={16} /> Upload document
          </button>
        </div>

        {error && <p role="alert" className="mt-6 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>}

        {showUpload && (
          <form onSubmit={handleUpload} className="mt-6 grid gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="text-sm font-medium text-slate-700">
                Document title
                <input value={title} onChange={(event) => setTitle(event.target.value)} required maxLength={255} placeholder="e.g. Employee handbook" className="mt-2 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-100" />
              </label>
              <label className="text-sm font-medium text-slate-700">
                File
                <input id="document-file" type="file" required accept=".pdf,.docx,.txt,.md,.markdown,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown" onChange={(event) => setFile(event.target.files?.[0] ?? null)} className="mt-2 block w-full text-sm text-slate-600 file:mr-3 file:rounded-md file:border-0 file:bg-slate-100 file:px-3 file:py-2 file:text-sm file:font-medium file:text-slate-700" />
              </label>
            </div>
            <label className="text-sm font-medium text-slate-700">
              Description <span className="font-normal text-slate-400">(optional)</span>
              <textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={2} maxLength={10000} placeholder="What is this document about?" className="mt-2 w-full rounded-md border border-slate-300 px-3 py-2 text-sm outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-100" />
            </label>
            <div className="flex justify-end gap-3">
              <button type="button" onClick={() => setShowUpload(false)} className="rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100">Cancel</button>
              <button disabled={isUploading || !file} className="rounded-md bg-violet-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{isUploading ? "Uploading..." : "Upload"}</button>
            </div>
          </form>
        )}

        <section className="mt-8 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
            <h2 className="text-sm font-semibold text-slate-900">Documents <span className="ml-1 text-slate-400">({documents.length})</span></h2>
            <button onClick={() => void refresh()} aria-label="Refresh documents" className="rounded-md p-2 text-slate-500 hover:bg-slate-100"><RefreshCw size={16} /></button>
          </div>
          {isLoading ? (
            <p role="status" className="px-5 py-12 text-center text-sm text-slate-500">Loading documents...</p>
          ) : documents.length === 0 ? (
            <div className="px-5 py-14 text-center">
              <FileText className="mx-auto text-slate-400" size={30} />
              <h3 className="mt-3 text-sm font-semibold text-slate-900">No documents yet</h3>
              <p className="mt-1 text-sm text-slate-500">Upload a PDF, Word document, text file or Markdown file to get started.</p>
            </div>
          ) : (
            <div className="divide-y divide-slate-100">
              {documents.map((item) => (
                <article key={item.document_id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="rounded-lg bg-violet-50 p-2.5 text-violet-700"><FileText size={19} /></div>
                    <div className="min-w-0">
                      <h3 className="truncate text-sm font-medium text-slate-900">{item.title}</h3>
                      <p className="mt-1 truncate text-xs text-slate-500">{item.latest_version?.original_filename ?? "No uploaded version"} · {item.latest_version ? formatSize(item.latest_version.size_bytes) : "—"}</p>
                    </div>
                  </div>
                  {item.latest_version && <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${statusClass(item.latest_version.status)}`}>{item.latest_version.status}</span>}
                </article>
              ))}
            </div>
          )}
        </section>
      </section>
    </main>
  );
}
