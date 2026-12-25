import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useBots } from "../api/hooks";
import type { Bot } from "../api/types";
import DeleteBotDialog from "../components/DeleteBotDialog";
import Icon from "../components/Icon";
import { ErrorBox, PageHeader } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { ExportBot, ImportBot } from "./Templates";

export function StatusBadge({ status }: { status: string }) {
  const cls = { live: "bg-green-100 text-green-800", paused: "bg-amber-100 text-amber-800", draft: "bg-slate-100 text-slate-700" }[status];
  return <span className={`rounded px-2 py-0.5 text-xs font-medium ${cls}`}>{status}</span>;
}

/** Where a bot stands, in words, and the one thing to do next. */
function standing(b: Bot): { label: string; tone: string; next: string | null } {
  const noKey = b.draft_config.llm.provider !== "fake" && !b.draft_config.llm.api_key_secret;
  if (b.status === "paused") return { label: "Paused", tone: "bg-amber-100 text-amber-800", next: "Turn it back on in the Bot builder" };
  if (!b.published_version)
    return { label: "Draft", tone: "bg-slate-100 text-slate-700", next: noKey ? "Choose an AI model key, then publish" : "Test it, then publish" };
  if (b.has_unpublished_changes) return { label: `Live · v${b.published_version}`, tone: "bg-green-100 text-green-800", next: "You have changes that are not published yet" };
  return { label: `Live · v${b.published_version}`, tone: "bg-green-100 text-green-800", next: noKey ? "Choose an AI model key" : null };
}

function BotCard({ b, canEdit }: { b: Bot; canEdit: boolean }) {
  const nav = useNavigate();
  const { setBotId } = useCurrentBot();
  const s = standing(b);
  const [deleting, setDeleting] = useState(false);
  const go = (to: string) => { setBotId(b.id); nav(to); };
  const btn = "rounded-md border border-slate-300 px-2.5 py-1 text-sm text-slate-700 hover:bg-slate-50";
  return (
    <article className="flex flex-col rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-1 flex items-start justify-between gap-3">
        <Link to={`/bots/${b.id}`} className="font-semibold text-slate-900 hover:text-indigo-700">{b.name}</Link>
        <span className={`shrink-0 rounded px-2 py-0.5 text-xs font-medium ${s.tone}`}>{s.label}</span>
      </div>
      <p className="text-xs text-slate-500">/{b.slug} · {b.draft_config.llm.provider} {b.draft_config.llm.model}</p>
      <div className={`my-3 rounded-md px-3 py-2 text-sm ${s.next ? "bg-amber-50 text-amber-900" : "bg-green-50 text-green-800"}`}>
        {s.next ? <>Next: {s.next}</> : "Ready and answering customers"}
      </div>
      <div className="mt-auto flex flex-wrap gap-2">
        {canEdit && <button className="rounded-md bg-indigo-600 px-2.5 py-1 text-sm font-medium text-white hover:bg-indigo-700" onClick={() => go(`/bots/${b.id}`)}>Edit</button>}
        {canEdit && <button className={btn} onClick={() => go("/knowledge")}>Knowledge</button>}
        {canEdit && <button className={btn} onClick={() => go("/playground")}>Test chat</button>}
        {canEdit && <button className={btn} onClick={() => go("/channels")}>Channels</button>}
        <button className={btn} onClick={() => go("/conversations")}>Conversations</button>
        {canEdit && (
          <button className="ml-auto rounded-md p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600" onClick={() => setDeleting(true)}
            aria-label={`Delete ${b.name}`} title="Delete bot">
            <Icon name="trash" className="h-[18px] w-[18px]" />
          </button>
        )}
      </div>
      {deleting && <DeleteBotDialog bot={b} onClose={() => setDeleting(false)} />}
    </article>
  );
}

export default function Bots() {
  const { orgId, can } = useAuth();
  const bots = useBots(orgId);
  const canEdit = can("editor");
  const items = bots.data?.items ?? [];

  if (!orgId)
    return (
      <p className="text-sm text-slate-500">
        Select an organization at the top, or <Link to="/orgs/new" className="text-indigo-700 hover:underline">create one</Link>.
      </p>
    );
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <PageHeader title="My bots" subtitle="Each bot has its own personality, knowledge, forms and channels." />
        {canEdit && (
          <Link to="/bots/new" className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700">+ New bot</Link>
        )}
      </div>
      <ErrorBox error={bots.error} />

      {!bots.isLoading && items.length === 0 ? (
        <div className="rounded-lg border-2 border-dashed border-slate-300 bg-white px-6 py-12 text-center">
          <h2 className="text-lg font-semibold">No bots yet</h2>
          <p className="mx-auto mt-1 max-w-md text-sm text-slate-500">Pick what your bot should do (hospital desk, school admissions, careers…) and it comes ready with forms and sample answers.</p>
          {canEdit && <Link to="/bots/new" className="mt-4 inline-block rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700">Create your first bot</Link>}
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((b) => <BotCard key={b.id} b={b} canEdit={canEdit} />)}
          {canEdit && (
            <Link to="/bots/new" className="flex min-h-[160px] flex-col items-center justify-center rounded-lg border-2 border-dashed border-slate-300 text-slate-500 hover:border-indigo-400 hover:text-indigo-700">
              <span className="text-2xl">+</span>
              <span className="text-sm font-medium">New bot</span>
            </Link>
          )}
        </div>
      )}

      {canEdit && (
        <details className="rounded-lg border border-slate-200 bg-white">
          <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-slate-700">Move bots between organizations (import / export a file)</summary>
          <div className="space-y-4 border-t border-slate-100 p-4">
            <ExportBot />
            <ImportBot />
          </div>
        </details>
      )}
    </div>
  );
}
