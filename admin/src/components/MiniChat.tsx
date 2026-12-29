import { useEffect, useRef, useState, type FormEvent } from "react";
import { streamSSE } from "../api/client";
import type { Bot } from "../api/types";
import { Rich } from "../pages/Playground";

// A plain text test chat with the bot's draft, for the New bot steps. The full Playground
// (voice call, debug trace) stays on its own page.
interface Btn { label: string; payload: string }
interface Turn { role: "user" | "bot"; text: string; tool?: string | null; buttons?: Btn[]; ref?: string | null }

export function MiniChat({ bot }: { bot: Bot }) {
  const cfg = bot.draft_config;
  const [turns, setTurns] = useState<Turn[]>([]);
  const [conv, setConv] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.scrollTo({ top: box.current.scrollHeight, behavior: "smooth" }); }, [turns]);

  async function send(text: string, payload?: string) {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError(null);
    setInput("");
    setTurns((t) => [...t.map((x) => (x.buttons ? { ...x, buttons: undefined } : x)), { role: "user", text }, { role: "bot", text: "" }]);
    const patch = (p: Partial<Turn>) => setTurns((t) => [...t.slice(0, -1), { ...t[t.length - 1], ...p }]);
    try {
      await streamSSE(`/bots/${bot.id}/playground/messages`, { text, conversation_id: conv, ...(payload ? { payload } : {}) }, (event, data) => {
        if (event === "session") setConv(data.conversation_id);
        else if (event === "token") setTurns((t) => [...t.slice(0, -1), { ...t[t.length - 1], text: t[t.length - 1].text + data.t, tool: null }]);
        else if (event === "tool") patch({ tool: data.status === "running" ? data.name : null });
        else if (event === "message") patch({ text: data.text, tool: null, buttons: data.buttons, ref: data.record?.ref_code });
        else if (event === "error") setError(data.message);
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setTurns((t) => t.slice(0, -1));
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    send(input);
  }

  return (
    <div className="flex h-[420px] flex-col rounded-lg border border-neutral-300 bg-white">
      <div ref={box} className="flex-1 space-y-3 overflow-y-auto p-4 text-sm">
        {cfg.greeting?.en && <div className="max-w-[85%] rounded-lg bg-neutral-100 px-3 py-2">{cfg.greeting.en}</div>}
        {turns.length === 0 && cfg.quick_replies?.length ? (
          <div className="flex flex-wrap gap-2">
            {cfg.quick_replies.map((q) => (
              <button key={q.label} type="button" onClick={() => send(q.text || q.label)} className="rounded-full border border-neutral-300 px-3 py-1 text-xs hover:border-neutral-500">{q.label}</button>
            ))}
          </div>
        ) : null}
        {turns.map((t, i) => (
          <div key={i} className={t.role === "user" ? "flex justify-end" : ""}>
            <div className={`max-w-[85%] rounded-lg px-3 py-2 ${t.role === "user" ? "bg-[#0b3327] text-white" : "bg-neutral-100"}`}>
              {t.text ? <Rich text={t.text} /> : <span className="text-neutral-400">{t.tool ? `Checking ${t.tool.replace(/_/g, " ")}…` : "…"}</span>}
              {t.ref && <div className="mt-2 rounded border border-dashed border-emerald-500 bg-white px-2 py-1 font-mono font-bold">{t.ref}</div>}
              {t.buttons?.length ? (
                <div className="mt-2 flex gap-2">
                  {t.buttons.map((b) => (
                    <button key={b.payload} type="button" disabled={busy} onClick={() => send(b.label, b.payload)}
                      className={`rounded-md px-3 py-1 text-xs font-medium ${b.payload.startsWith("confirm:") ? "bg-[#0b3327] text-white" : "bg-white ring-1 ring-neutral-300"}`}>{b.label}</button>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        ))}
      </div>
      {error && <p className="border-t border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">{error}</p>}
      <form onSubmit={submit} className="flex gap-2 border-t border-neutral-200 p-3">
        <input className="flex-1 rounded-md border border-neutral-300 px-3 py-2 text-sm outline-none focus:border-[#0b3327]" value={input} maxLength={2000}
          onChange={(e) => setInput(e.target.value)} placeholder="Ask something… (English, हिंदी or Hinglish)" />
        <button type="submit" disabled={busy || !input.trim()} className="rounded-md bg-[#0b3327] px-4 text-sm font-medium text-white disabled:opacity-50">{busy ? "…" : "Send"}</button>
      </form>
    </div>
  );
}
