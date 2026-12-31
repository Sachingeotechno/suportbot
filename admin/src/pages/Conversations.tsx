import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useConversations, useOperatorReply, useRelease, useTakeover, useThread } from "../api/hooks";
import type { ChatMessage, ConversationDetail, ConversationRow } from "../api/types";
import { Badge, Button, Card, ErrorBox, Input, PageHeader, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { useLiveEvents } from "../lib/live";

const when = (s: string) => {
  const d = new Date(s);
  return d.toDateString() === new Date().toDateString() ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : d.toLocaleDateString();
};
const who = (c: { contact: ConversationRow["contact"]; channel: string }) =>
  c.contact?.name || c.contact?.phone || (c.channel === "widget" ? "Website visitor" : c.channel);

function ModeBadge({ c }: { c: Pick<ConversationRow, "mode" | "outcome"> & { waiting?: boolean } }) {
  if (c.mode === "human")
    return <span className={`rounded px-2 py-0.5 text-xs font-medium ${c.waiting ? "bg-amber-100 text-amber-800" : "bg-indigo-100 text-indigo-800"}`}>{c.waiting ? "waiting" : "human"}</span>;
  if (c.mode === "closed") return <Badge>closed</Badge>;
  return <Badge>{c.outcome ?? "bot"}</Badge>;
}

function Bubble({ m }: { m: ChatMessage }) {
  if (m.role === "tool")
    return (
      <details className="mx-8 text-xs text-slate-500">
        <summary className="cursor-pointer">⚙ {m.tool_name}</summary>
        <pre className="mt-1 overflow-x-auto rounded bg-slate-50 p-2">{JSON.stringify({ args: m.tool_args, result: m.tool_result }, null, 2)}</pre>
      </details>
    );
  if (m.role === "system") return <p className="text-center text-xs text-slate-500">— {m.text} —</p>;
  const mine = m.role === "user";
  const style = mine ? "bg-slate-100 text-slate-900" : m.role === "operator" ? "bg-emerald-600 text-white" : "bg-indigo-600 text-white";
  return (
    <div className={`flex ${mine ? "justify-start" : "justify-end"}`}>
      <div className="max-w-[75%]">
        <div className={`whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${style}`}>{m.text}</div>
        <div className={`mt-0.5 text-[11px] text-slate-400 ${mine ? "" : "text-right"}`}>
          {m.role === "operator" ? `${m.author ?? "Operator"} · ` : m.role === "assistant" ? "Bot · " : ""}
          {when(m.created_at)}
          {m.record?.ref_code && <> · 🎫 {m.record.ref_code}</>}
          {m.feedback === -1 && " · 👎"}
          {m.feedback === 1 && " · 👍"}
          {m.unanswered && " · unanswered"}
        </div>
      </div>
    </div>
  );
}

const CHANNEL: Record<string, string> = { phone: "Phone call", whatsapp: "WhatsApp", widget: "Website chat", api: "API", voice: "Voice" };
const channelName = (c: string) => CHANNEL[c] ?? c;
const stamp = (s: string) => new Date(s).toLocaleString([], { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

function Transcript({ id }: { id: string }) {
  const { me, can } = useAuth();
  const q = useThread(id);
  const takeover = useTakeover();
  const release = useRelease();
  const reply = useOperatorReply();
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const c: ConversationDetail | undefined = q.data;
  const total = c?.sessions?.reduce((n, x) => n + x.messages.length, 0) ?? c?.messages.length;
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [id, total]);
  if (!c) return <Card><ErrorBox error={q.error} />{q.isLoading && <p className="text-sm text-slate-500">Loading…</p>}</Card>;
  const mine = c.mode === "human" && c.assigned_to === me?.user.id;
  const canReply = c.mode === "human" && (mine || can("org_admin"));

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!text.trim()) return;
    await reply.mutateAsync({ id, text: text.trim() });
    setText("");
  }
  return (
    <Card
      title={`${who(c)} · ${(c.sessions?.length ?? 1) > 1 ? `${c.sessions!.length} conversations` : `${c.bot_name ?? ""} · ${channelName(c.channel)}`}`}
      actions={<>
        <ModeBadge c={c} />
        {c.mode === "bot" && <Button onClick={() => takeover.mutate(id)} disabled={takeover.isPending}>Take over</Button>}
        {c.mode === "human" && !mine && <Button variant="secondary" onClick={() => takeover.mutate(id)} disabled={takeover.isPending}>Take over from {c.assigned_name ?? "the bot queue"}</Button>}
        {c.mode === "human" && (mine || can("org_admin")) && <Button variant="secondary" onClick={() => release.mutate(id)} disabled={release.isPending}>Hand back to bot</Button>}
      </>}
    >
      {c.handoff_reason && c.mode === "human" && (
        <p className="mb-3 rounded bg-amber-50 px-3 py-2 text-xs text-amber-900">Handoff reason: {c.handoff_reason}</p>
      )}
      <div className="max-h-[60vh] space-y-2 overflow-y-auto pr-1">
        {(c.sessions ?? [{ id: c.id, bot_name: c.bot_name, channel: c.channel, outcome: c.outcome, started_at: c.started_at, messages: c.messages }]).map((x) => (
          <div key={x.id} className="space-y-2">
            <div className="sticky top-0 z-10 flex items-center gap-3 bg-white/95 py-1.5 text-[11px] text-slate-500 backdrop-blur">
              <span className="h-px flex-1 bg-slate-200" />
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5">{channelName(x.channel)} · {stamp(x.started_at)}{x.outcome ? ` · ${x.outcome}` : ""}{x.bot_name && x.bot_name !== c.bot_name ? ` · ${x.bot_name}` : ""}</span>
              <span className="h-px flex-1 bg-slate-200" />
            </div>
            {x.messages.length ? x.messages.map((m) => <Bubble key={m.id} m={m} />) : <p className="text-center text-xs text-slate-400">No messages</p>}
          </div>
        ))}
        <div ref={end} />
      </div>
      {c.records.length > 0 && (
        <div className="mt-3 border-t border-slate-100 pt-2 text-xs text-slate-600">
          Records: {c.records.map((r) => <span key={r.id} className="mr-3">{r.entity_label} <b>{r.ref_code}</b> ({r.status ?? "—"})</span>)}
        </div>
      )}
      <ErrorBox error={takeover.error || release.error || reply.error} />
      {canReply ? (
        <form onSubmit={send} className="mt-3 flex gap-2">
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Type a reply to the visitor…" maxLength={2000} autoFocus />
          <Button type="submit" disabled={reply.isPending || !text.trim()}>Send</Button>
        </form>
      ) : c.mode === "bot" ? (
        <p className="mt-3 text-xs text-slate-500">The bot is answering. Take over to reply yourself; the bot stays silent until you hand it back.</p>
      ) : null}
    </Card>
  );
}

export default function Conversations() {
  const { orgId } = useAuth();
  const { bots } = useCurrentBot();
  const qc = useQueryClient();
  const [filters, setFilters] = useState({ bot_id: "", mode: "", channel: "", outcome: "", q: "" });
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | null>(null);
  const list = useConversations(orgId, filters, page);
  const [live, setLive] = useState(true);

  useLiveEvents(!!orgId && live, (e) => {
    qc.invalidateQueries({ queryKey: ["conversations"] });
    qc.invalidateQueries({ queryKey: ["waiting"] });
    if (e.conversation_id) qc.invalidateQueries({ queryKey: ["conversation", e.conversation_id] });
    if (e.kind === "handoff" && document.hidden && "Notification" in window && Notification.permission === "granted")
      new Notification("A visitor asked for a person", { body: String(e.reason ?? "") });
  });
  useEffect(() => {
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(() => {});
  }, []);
  const set = (p: Partial<typeof filters>) => { setFilters({ ...filters, ...p }); setPage(1); };
  const pages = list.data ? Math.max(1, Math.ceil(list.data.total / list.data.size)) : 1;

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Conversations" subtitle="Live inbox, one row per person with all their calls and chats. Chats waiting for a person are on top; take one over to reply, then hand it back to the bot." />
        <label className="flex items-center gap-2 text-xs text-slate-600"><input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> Live updates</label>
      </div>
      <div className="flex flex-wrap gap-2">
        <div className="w-44"><Select value={filters.bot_id} onChange={(e) => set({ bot_id: e.target.value })}><option value="">All bots</option>{bots.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</Select></div>
        <div className="w-36"><Select value={filters.mode} onChange={(e) => set({ mode: e.target.value })}><option value="">Any mode</option><option value="human">Human</option><option value="bot">Bot</option><option value="closed">Closed</option></Select></div>
        <div className="w-36"><Select value={filters.channel} onChange={(e) => set({ channel: e.target.value })}><option value="">Any channel</option><option value="widget">Website</option><option value="phone">Phone</option><option value="whatsapp">WhatsApp</option><option value="api">API</option></Select></div>
        <div className="w-36"><Select value={filters.outcome} onChange={(e) => set({ outcome: e.target.value })}><option value="">Any outcome</option><option value="booked">Booked</option><option value="resolved">Resolved</option><option value="handoff">Handoff</option></Select></div>
        <div className="w-56"><Input placeholder="Search name, phone, text…" value={filters.q} onChange={(e) => set({ q: e.target.value })} /></div>
      </div>
      <div className="grid gap-4 lg:grid-cols-[380px_1fr]">
        <Card>
          <ErrorBox error={list.error} />
          <ul className="-m-4 divide-y divide-slate-100">
            {list.data?.items.map((c) => (
              <li key={c.id}>
                <button onClick={() => setSelected(c.id)} className={`block w-full px-4 py-3 text-left hover:bg-slate-50 ${selected === c.id ? "bg-indigo-50" : ""}`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium text-slate-800">{who(c)}</span>
                    <span className="shrink-0 text-[11px] text-slate-400">{when(c.last_message_at)}</span>
                  </div>
                  <div className="mt-0.5 flex items-center justify-between gap-2">
                    <span className="truncate text-xs text-slate-500">{c.last_message ? `${c.last_message.role === "user" ? "" : c.last_message.role === "operator" ? "You: " : "Bot: "}${c.last_message.text}` : "—"}</span>
                    <ModeBadge c={c} />
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-400">
                    {(c.channels ?? [c.channel]).map(channelName).join(", ")}
                    {(c.conversation_count ?? 1) > 1 ? ` · ${c.conversation_count} conversations` : ` · ${c.bot_name}`} · {c.message_count} msgs
                  </div>
                </button>
              </li>
            ))}
          </ul>
          {list.data?.items.length === 0 && <p className="py-6 text-center text-sm text-slate-500">No conversations yet.</p>}
          {pages > 1 && (
            <div className="mt-6 flex items-center justify-between text-xs">
              <Button variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ Prev</Button>
              <span>{page} / {pages}</span>
              <Button variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next ›</Button>
            </div>
          )}
        </Card>
        {selected ? <Transcript id={selected} /> : <Card><p className="py-10 text-center text-sm text-slate-500">Pick a conversation to read the transcript.</p></Card>}
      </div>
    </div>
  );
}
