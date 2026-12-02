"use client";

import {
  describeError,
  hasPermission,
  type KnowledgeAudience,
  type KnowledgeCategory,
  type KnowledgeSearchResult,
} from "@gymnexus/api-client";
import { useState } from "react";

import { AiNotice } from "@/components/ai/AiShared";
import { Alert, Badge, Button, Card, FullPageSpinner, SelectField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const STATUS_TONES = { pending: "neutral", processing: "blue", indexed: "green", failed: "red" } as const;
const CATEGORIES: KnowledgeCategory[] = ["exercise", "workout", "training", "nutrition", "general_fitness"];

/** Owners/managers: upload, approve, reprocess and delete knowledge documents; test search. */
export default function KnowledgePage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const allowed = hasPermission(activeMembership, "knowledge:manage");
  const docs = useApiData(allowed ? `knowledge:${gymId}` : null, () => api.knowledge.list(gymId, { limit: 100 }));
  const [file, setFile] = useState<File | null>(null);
  const [form, setForm] = useState({ title: "", category: "exercise" as KnowledgeCategory, audience: "members" as KnowledgeAudience, confirm: false });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<KnowledgeSearchResult | null>(null);

  if (!activeMembership) return null;
  if (!allowed) return <Alert tone="warning">Only gym owners and managers can manage the knowledge base.</Alert>;

  async function run(task: () => Promise<unknown>, success: string) {
    setBusy(true);
    setMessage(null);
    try {
      await task();
      docs.reload();
      setMessage({ tone: "success", text: success });
    } catch (err) {
      setMessage({ tone: "error", text: describeError(err) });
    } finally {
      setBusy(false);
    }
  }

  async function upload() {
    if (!file) return;
    await run(
      () => api.knowledge.upload(gymId, { file, filename: file.name, title: form.title, category: form.category, audience: form.audience, confirm_no_personal_data: form.confirm }),
      "Uploaded. Processing runs in the background; approve the document once it is indexed.",
    );
    setForm({ ...form, title: "", confirm: false });
    setFile(null);
  }

  async function search() {
    setMessage(null);
    try {
      setResults(await api.knowledge.search(gymId, query));
    } catch (err) {
      setMessage({ tone: "error", text: describeError(err) });
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Knowledge base</h1>
      <Alert tone="info">
        Upload general fitness, exercise, training or nutrition reference material (.txt, .md, .pdf). Never upload member records or health information - documents
        with personal data are rejected. AI answers only use documents you approve.
      </Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      <Card title="Upload a document">
        <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void upload(); }}>
          <TextField name="title" label="Title" required maxLength={200} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          <label className="text-sm">
            <span className="mb-1 block font-medium">File</span>
            <input type="file" accept=".txt,.md,.markdown,.pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          <SelectField name="category" label="Category" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value as KnowledgeCategory })}
            options={CATEGORIES.map((c) => ({ value: c, label: c.replace("_", " ") }))} />
          <SelectField name="who-can-retrieve-it" label="Who can retrieve it" value={form.audience} onChange={(e) => setForm({ ...form, audience: e.target.value as KnowledgeAudience })}
            options={[{ value: "members", label: "Members and staff" }, { value: "staff", label: "Staff only" }]} />
          <label className="flex items-start gap-2 text-sm sm:col-span-2">
            <input type="checkbox" className="mt-1" checked={form.confirm} onChange={(e) => setForm({ ...form, confirm: e.target.checked })} />
            I confirm this document contains no member records or personal health information.
          </label>
          <div className="sm:col-span-2">
            <Button type="submit" loading={busy} disabled={!file || !form.title || !form.confirm}>Upload</Button>
          </div>
        </form>
      </Card>
      <Card title="Documents" actions={<Button variant="ghost" onClick={docs.reload}>Refresh</Button>}>
        {docs.loading && !docs.data ? (
          <FullPageSpinner label="Loading documents…" />
        ) : docs.error ? (
          <Alert tone="error">{docs.error}</Alert>
        ) : !docs.data?.items.length ? (
          <p className="text-sm text-zinc-500">No documents yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-zinc-500">
                <tr><th className="py-2">Title</th><th>Category</th><th>Status</th><th>Approved</th><th>Added</th><th /></tr>
              </thead>
              <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                {docs.data.items.map((d) => (
                  <tr key={d.id}>
                    <td className="py-2">
                      <span className="font-medium">{d.title}</span>
                      <span className="block text-xs text-zinc-500">{d.filename} · {d.audience === "staff" ? "staff only" : "members"}{d.chunk_count ? ` · ${d.chunk_count} passages` : ""}</span>
                    </td>
                    <td>{d.category.replace("_", " ")}</td>
                    <td>
                      <Badge tone={STATUS_TONES[d.status]}>{d.status}</Badge>
                      {d.error_code && <span className="block text-xs text-red-600">{d.error_code.replace(/_/g, " ")}</span>}
                    </td>
                    <td>{d.approved ? <Badge tone="green">Approved</Badge> : <Badge>Not approved</Badge>}</td>
                    <td>{formatDate(d.created_at)}</td>
                    <td className="space-x-1 whitespace-nowrap text-right">
                      <Button variant="ghost" disabled={busy} onClick={() => void run(() => api.knowledge.setApproval(gymId, d.id, !d.approved), d.approved ? "Approval withdrawn." : "Approved.")}>
                        {d.approved ? "Unapprove" : "Approve"}
                      </Button>
                      {(d.status === "failed" || d.status === "indexed") && (
                        <Button variant="ghost" disabled={busy} onClick={() => void run(() => api.knowledge.reprocess(gymId, d.id), "Reprocessing started.")}>Reprocess</Button>
                      )}
                      <Button variant="ghost" disabled={busy} onClick={() => { if (window.confirm(`Delete "${d.title}"?`)) void run(() => api.knowledge.remove(gymId, d.id), "Deleted."); }}>Delete</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="Test search" description="Shows what the AI assistants can retrieve (approved, indexed documents only).">
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void search(); }}>
          <TextField name="question" label="Question" value={query} onChange={(e) => setQuery(e.target.value)} minLength={3} />
          <Button type="submit" variant="secondary" disabled={query.trim().length < 3}>Search</Button>
        </form>
        {results && (
          <div className="mt-3 space-y-2">
            <AiNotice disclaimer={results.disclaimer} />
            {results.results.length === 0 ? <p className="text-sm text-zinc-500">No matching passages.</p> : results.results.map((r) => (
              <div key={`${r.document_id}:${r.chunk_index}`} className="rounded-md border border-zinc-200 p-2 text-sm dark:border-zinc-800">
                <p className="text-xs text-zinc-500">{r.source} · score {r.score}</p>
                <p className="mt-1 whitespace-pre-wrap">{r.text}</p>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
