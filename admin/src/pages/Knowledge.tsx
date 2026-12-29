import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { useAddSource, useChunks, useDeleteSource, useKnowledge, useReindexSource, useTestSearch } from "../api/hooks";
import type { KnowledgeSource } from "../api/types";
import BotPicker from "../components/BotPicker";
import { Button, Card, ErrorBox, Field, Input, PageHeader, Table } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";

const STATUS: Record<KnowledgeSource["status"], string> = {
  queued: "bg-slate-100 text-slate-700",
  processing: "bg-blue-100 text-blue-800",
  ready: "bg-green-100 text-green-800",
  failed: "bg-red-100 text-red-800",
};
const ACCEPT = ".pdf,.docx,.xlsx,.csv,.txt,.md,.png,.jpg,.jpeg,.webp";

function fmtSize(n: number | null) {
  if (!n) return "";
  return n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`;
}

export function AddSources({ botId }: { botId: string }) {
  const add = useAddSource(botId);
  const fileRef = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [url, setUrl] = useState("");
  const [q, setQ] = useState("");
  const [a, setA] = useState("");

  async function upload(files: FileList | null) {
    for (const f of Array.from(files ?? [])) {
      const fd = new FormData();
      fd.append("kind", "file");
      fd.append("file", f);
      await add.mutateAsync(fd);
    }
  }
  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDrag(false);
    upload(e.dataTransfer.files);
  }
  async function addUrl(e: FormEvent) {
    e.preventDefault();
    const fd = new FormData();
    fd.append("kind", "url");
    fd.append("url", url);
    await add.mutateAsync(fd);
    setUrl("");
  }
  async function addQa(e: FormEvent) {
    e.preventDefault();
    const fd = new FormData();
    fd.append("kind", "qa");
    fd.append("question", q);
    fd.append("answer", a);
    await add.mutateAsync(fd);
    setQ("");
    setA("");
  }

  return (
    <Card title="Add knowledge">
      <ErrorBox error={add.error} />
      <div
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={onDrop}
        onClick={() => fileRef.current?.click()}
        className={`mt-2 cursor-pointer rounded-lg border-2 border-dashed p-6 text-center text-sm ${drag ? "border-indigo-400 bg-indigo-50" : "border-slate-300 text-slate-500"}`}
      >
        {add.isPending ? "Uploading…" : "Drop files here or click to upload — PDF, DOCX, XLSX, CSV, TXT, MD, or images and scanned PDFs (read by OCR; max 20 MB, images 14 MB)"}
        <input ref={fileRef} type="file" accept={ACCEPT} multiple hidden onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <form onSubmit={addUrl} className="space-y-2">
          <Field label="Web page URL"><Input type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://citycare.example/visiting-hours" required /></Field>
          <Button type="submit" variant="secondary" disabled={add.isPending}>Add URL</Button>
        </form>
        <form onSubmit={addQa} className="space-y-2">
          <Field label="Question"><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Is parking free?" required /></Field>
          <Field label="Answer"><Input value={a} onChange={(e) => setA(e.target.value)} placeholder="Yes, parking is free for patients." required /></Field>
          <Button type="submit" variant="secondary" disabled={add.isPending}>Add Q&amp;A</Button>
        </form>
      </div>
    </Card>
  );
}

function ChunkPreview({ sourceId }: { sourceId: string }) {
  const chunks = useChunks(sourceId);
  return (
    <tr>
      <td colSpan={5} className="bg-slate-50 px-3 py-2">
        {chunks.isLoading && <p className="text-xs text-slate-500">Loading chunks…</p>}
        <ol className="max-h-80 space-y-2 overflow-y-auto">
          {chunks.data?.map((c) => (
            <li key={c.id} className="rounded border border-slate-200 bg-white p-2 text-xs">
              <div className="mb-1 text-slate-400">#{c.ord + 1}{c.metadata.page ? ` · page ${c.metadata.page}` : ""}</div>
              <pre className="whitespace-pre-wrap font-sans text-slate-700">{c.content}</pre>
            </li>
          ))}
        </ol>
      </td>
    </tr>
  );
}

function TestSearch({ botId }: { botId: string }) {
  const search = useTestSearch(botId);
  const [q, setQ] = useState("");
  return (
    <Card title="Test search">
      <form onSubmit={(e) => { e.preventDefault(); search.mutate(q); }} className="flex gap-2">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="OPD timings?" required />
        <Button type="submit" disabled={search.isPending}>Search</Button>
      </form>
      <ErrorBox error={search.error} />
      {search.data && search.data.length === 0 && <p className="mt-3 text-sm text-slate-500">No chunks above the minimum score.</p>}
      <ol className="mt-3 space-y-2">
        {search.data?.map((h, i) => (
          <li key={h.chunk_id} className="rounded border border-slate-200 p-2 text-xs">
            <div className="mb-1 flex gap-3 text-slate-500">
              <span className="font-medium text-slate-700">[{i + 1}] {h.source}</span>
              <span>fused {h.score}</span>
              <span>vector {h.vector_score ?? "—"}</span>
              <span>keyword {h.keyword_score ?? "—"}</span>
            </div>
            <pre className="whitespace-pre-wrap font-sans text-slate-700">{h.content}</pre>
          </li>
        ))}
      </ol>
    </Card>
  );
}

export default function Knowledge() {
  const { orgId, can } = useAuth();
  const current = useCurrentBot();
  const sources = useKnowledge(current.botId);
  const del = useDeleteSource(current.botId);
  const reindex = useReindexSource(current.botId);
  const [open, setOpen] = useState<string | null>(null);

  if (!orgId) return <p className="text-sm text-slate-500">Select an organization first.</p>;
  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between">
        <PageHeader title="Knowledge base" subtitle="Documents the bot answers from. Each is split into chunks and indexed for search." />
        <BotPicker current={current} />
      </div>
      {current.botId && (
        <>
          {can("editor") && <AddSources botId={current.botId} />}
          <Card title="Sources">
            <ErrorBox error={sources.error || del.error || reindex.error} />
            <Table head={["Title", "Type", "Status", "Chunks", ""]}>
              {sources.data?.flatMap((s) => [
                <tr key={s.id}>
                  <td className="px-3 py-2">
                    <div className="font-medium">{s.title}</div>
                    <div className="text-xs text-slate-500">{s.url ?? fmtSize(s.size_bytes)}</div>
                  </td>
                  <td className="px-3 py-2 text-xs uppercase text-slate-500">{s.kind}</td>
                  <td className="px-3 py-2">
                    <span className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS[s.status]}`}>{s.status}</span>
                    {s.error && <div className="mt-1 max-w-xs text-xs text-red-700">{s.error}</div>}
                  </td>
                  <td className="px-3 py-2">{s.chunk_count}</td>
                  <td className="space-x-1 whitespace-nowrap px-3 py-2 text-right">
                    <Button variant="ghost" disabled={!s.chunk_count} onClick={() => setOpen(open === s.id ? null : s.id)}>
                      {open === s.id ? "Hide" : "Chunks"}
                    </Button>
                    {can("editor") && (
                      <>
                        <Button variant="ghost" disabled={s.status === "queued" || s.status === "processing"} onClick={() => reindex.mutate(s.id)}>Re-index</Button>
                        <Button variant="danger" onClick={() => confirm(`Delete "${s.title}" and its chunks?`) && del.mutate(s.id)}>Delete</Button>
                      </>
                    )}
                  </td>
                </tr>,
                open === s.id ? <ChunkPreview key={`${s.id}-chunks`} sourceId={s.id} /> : null,
              ])}
            </Table>
            {sources.data?.length === 0 && <p className="py-4 text-center text-sm text-slate-500">No sources yet.</p>}
          </Card>
          <TestSearch botId={current.botId} />
        </>
      )}
    </div>
  );
}
