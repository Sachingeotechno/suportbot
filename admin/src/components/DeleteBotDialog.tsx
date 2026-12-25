import { useEffect, useState } from "react";
import { useDeleteBot } from "../api/hooks";
import type { Bot } from "../api/types";
import Icon from "./Icon";
import { ErrorBox } from "./ui";

/** Deleting a bot removes everything it owns, so the name must be typed to confirm. */
export default function DeleteBotDialog({ bot, onClose, onDeleted }: { bot: Bot; onClose: () => void; onDeleted?: () => void }) {
  const del = useDeleteBot();
  const [typed, setTyped] = useState("");
  const live = bot.status === "live" && !!bot.published_version;
  const ok = typed.trim() === bot.name.trim();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !del.isPending) onClose(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose, del.isPending]);

  async function confirm() {
    if (!ok) return;
    await del.mutateAsync(bot.id);
    onDeleted?.();
    onClose();
  }

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-slate-900/40 p-4" onMouseDown={(e) => { if (e.target === e.currentTarget && !del.isPending) onClose(); }}>
      <div role="dialog" aria-modal="true" aria-labelledby="del-bot-title" className="w-full max-w-[480px] rounded-xl border border-slate-200 bg-white shadow-xl">
        <div className="flex items-start gap-3 border-b border-slate-200 px-5 py-4">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-red-50 text-red-600"><Icon name="trash" className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1">
            <h2 id="del-bot-title" className="text-[17px] font-semibold text-ink">Delete {bot.name}?</h2>
            <p className="mt-0.5 text-sm text-slate-500">This cannot be undone.</p>
          </div>
          <button aria-label="Close" className="rounded p-1 text-slate-400 hover:text-ink" onClick={onClose} disabled={del.isPending}>
            <Icon name="x" className="h-4 w-4" />
          </button>
        </div>
        <div className="space-y-4 px-5 py-4 text-sm text-slate-700">
          <div>
            <p className="font-medium text-ink">These are deleted with it:</p>
            <ul className="mt-1.5 list-disc space-y-0.5 pl-5">
              <li>Its knowledge, lists and forms, actions and published versions</li>
              <li>All saved records (bookings, queries, leads…)</li>
              <li>All conversations and call transcripts</li>
              <li>Its website chat keys, WhatsApp and phone connections</li>
            </ul>
          </div>
          {live && (
            <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-amber-900">
              This bot is live. The website chat, WhatsApp and phone number connected to it stop answering at once.
              To stop it for a while instead, pause it in the Bot builder.
            </p>
          )}
          <label className="block">
            <span className="mb-1 block">Type <b className="font-semibold text-ink">{bot.name}</b> to confirm</span>
            <input autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void confirm(); }}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-red-400 focus:ring-2 focus:ring-red-100" />
          </label>
          <ErrorBox error={del.error} />
        </div>
        <div className="flex justify-end gap-2 border-t border-slate-200 px-5 py-3">
          <button className="rounded-lg px-3.5 py-2 text-sm font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50" onClick={onClose} disabled={del.isPending}>Cancel</button>
          <button className="rounded-lg bg-red-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-40" disabled={!ok || del.isPending} onClick={() => void confirm()}>
            {del.isPending ? "Deleting…" : "Delete bot"}
          </button>
        </div>
      </div>
    </div>
  );
}
