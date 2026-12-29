import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, currentOrg, streamSSE, tokens } from "../api/client";
import BotPicker from "../components/BotPicker";
import { Button, ErrorBox, PageHeader } from "../components/ui";
import { useCurrentBot } from "../lib/currentBot";
import { CALL_ENDED_TEXT, VoiceCall, wsUrl, type VoiceEvent, type VoiceState } from "../lib/voiceCall";

interface Citation { n: number; title: string; page?: number | null }
interface ChatButton { label: string; payload: string }
interface TokenCard { action: string; ref_code: string | null; fields: Record<string, unknown>; lines?: [string, string][]; message?: string }
interface Turn { role: "user" | "bot"; text: string; voice?: boolean; citations?: Citation[]; tool?: string | null; buttons?: ChatButton[]; record?: TokenCard }
interface Debug {
  model?: string;
  lang?: string;
  query_rewrite?: string;
  retrieved: { n: number; source: string; score: number; vector_score: number | null; keyword_score: number | null; content: string }[];
  tool_calls: { name: string; args: Record<string, unknown>; result: unknown; ms: number }[];
  usage?: { tokens_in: number; tokens_out: number };
  latency_ms?: number;
  errors: string[];
  confirmation?: string;
  state?: { pending_action?: { id: string; action: string; status: string; summary?: string } };
}

/** Minimal safe rendering: escape everything, then allow **bold** and [n] chips. */
export function Rich({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|\[\d{1,2}\])/g);
  return (
    <span className="whitespace-pre-wrap">
      {parts.map((p, i) =>
        /^\*\*[^*]+\*\*$/.test(p) ? <strong key={i}>{p.slice(2, -2)}</strong>
        : /^\[\d{1,2}\]$/.test(p) ? <sup key={i} className="ml-0.5 rounded bg-indigo-100 px-1 text-[10px] text-indigo-700">{p.slice(1, -1)}</sup>
        : <span key={i}>{p}</span>,
      )}
    </span>
  );
}

function DebugPanel({ debug }: { debug: Debug | null }) {
  if (!debug) return <p className="text-xs text-slate-500">Send a message to see retrieved chunks, tool calls, tokens and latency.</p>;
  return (
    <div className="space-y-4 text-xs">
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1">
        <dt className="text-slate-500">Model</dt><dd className="font-mono">{debug.model}</dd>
        <dt className="text-slate-500">Language</dt><dd>{debug.lang}</dd>
        <dt className="text-slate-500">Tokens</dt><dd>{debug.usage ? `${debug.usage.tokens_in} in / ${debug.usage.tokens_out} out` : "—"}</dd>
        <dt className="text-slate-500">Latency</dt><dd>{debug.latency_ms} ms</dd>
        {debug.confirmation && (<><dt className="text-slate-500">Confirmation</dt><dd>{debug.confirmation}</dd></>)}
        {debug.state?.pending_action && (<><dt className="text-slate-500">Pending action</dt><dd>{debug.state.pending_action.action} · {debug.state.pending_action.status}</dd></>)}
        {debug.query_rewrite && (<><dt className="text-slate-500">Search query</dt><dd>{debug.query_rewrite}</dd></>)}
      </dl>
      {debug.errors.length > 0 && (
        <div className="rounded bg-red-50 p-2 text-red-700">{debug.errors.map((e, i) => <div key={i}>{e}</div>)}</div>
      )}
      <div>
        <h3 className="mb-1 font-semibold text-slate-700">Retrieved chunks ({debug.retrieved.length})</h3>
        {debug.retrieved.map((r) => (
          <details key={r.n} className="mb-1 rounded border border-slate-200 p-1.5">
            <summary className="cursor-pointer">[{r.n}] {r.source} · {r.vector_score ?? "—"} / {r.keyword_score ?? "—"}</summary>
            <pre className="mt-1 whitespace-pre-wrap font-sans text-slate-600">{r.content}</pre>
          </details>
        ))}
      </div>
      <div>
        <h3 className="mb-1 font-semibold text-slate-700">Tool calls ({debug.tool_calls.length})</h3>
        {debug.tool_calls.map((t, i) => (
          <details key={i} className="mb-1 rounded border border-slate-200 p-1.5">
            <summary className="cursor-pointer font-mono">{t.name}({JSON.stringify(t.args)}) · {t.ms} ms</summary>
            <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap font-mono text-slate-600">{JSON.stringify(t.result, null, 2)}</pre>
          </details>
        ))}
      </div>
    </div>
  );
}

export default function Playground() {
  const current = useCurrentBot();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [debug, setDebug] = useState<Debug | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const [call, setCall] = useState<VoiceCall | null>(null);
  const [callState, setCallState] = useState<VoiceState | null>(null);
  const [callNote, setCallNote] = useState<string | null>(null);
  const speaking = useRef<"user" | "bot" | null>(null);
  const cfg = current.bot?.draft_config;

  function reset() {
    call?.stop();
    setTurns([]);
    setConversationId(null);
    setDebug(null);
    setError(null);
  }
  useEffect(() => {
    reset();
  }, [current.botId]);
  useEffect(() => {
    // Block body on purpose: newer browsers return a Promise from scrollIntoView, and an
    // effect must not return anything but a cleanup function.
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns]);

  // ---------- voice call (decision 72) ----------
  async function startCall() {
    if (!current.botId || call) return;
    setError(null);
    setCallNote(null);
    await api("/auth/me").catch(() => undefined); // refreshes an expired access token first
    const c = new VoiceCall(wsUrl(location.origin, `/api/admin/bots/${current.botId}/playground/voice`),
      { access_token: tokens.access, org_id: currentOrg.get(), conversation_id: conversationId },
      onVoice, (st, why) => {
        setCallState(st);
        if (st === "ended") {
          setCall(null);
          speaking.current = null;
          setCallNote(why && CALL_ENDED_TEXT[why] ? CALL_ENDED_TEXT[why].en : why === "stopped" ? "Call ended." : `Call ended (${why}).`);
        }
      }, `${location.origin}/voice-worklet.js`);
    setCall(c);
    setCallState("connecting");
    await c.begin();
  }

  function onVoice(e: VoiceEvent) {
    if (e.type === "ready") setConversationId(e.conversation_id);
    else if (e.type === "transcript") {
      const role = e.role === "user" ? "user" : "bot";
      setTurns((t) => (speaking.current === role && t.length && t[t.length - 1].role === role
        ? [...t.slice(0, -1), { ...t[t.length - 1], text: t[t.length - 1].text + e.text, tool: null }]
        : [...t, { role, text: e.text, voice: true }]));
      speaking.current = role;
    } else if (e.type === "tool") {
      setTurns((t) => (t.length && t[t.length - 1].role === "bot" ? [...t.slice(0, -1), { ...t[t.length - 1], tool: e.status === "running" ? e.name : null }]
        : e.status === "running" ? [...t, { role: "bot", text: "", tool: e.name, voice: true }] : t));
      speaking.current = "bot";
    } else if (e.type === "buttons" || e.type === "record") {
      const patch = e.type === "buttons" ? { buttons: e.buttons } : { record: e.record };
      setTurns((t) => {
        const cleared = e.type === "buttons" ? t.map((x) => (x.buttons ? { ...x, buttons: undefined } : x)) : t;
        return cleared.length && cleared[cleared.length - 1].role === "bot"
          ? [...cleared.slice(0, -1), { ...cleared[cleared.length - 1], ...patch }] : [...cleared, { role: "bot", text: "", voice: true, ...patch }];
      });
      speaking.current = "bot";
    } else if (e.type === "turn_end") speaking.current = null;
    else if (e.type === "debug") setDebug({ model: "voice (Gemini Live)", retrieved: [], ...e } as unknown as Debug);
    else if (e.type === "error") setError(new Error(e.message));
  }

  async function send(text: string, payload?: string) {
    if (call) {
      if (payload) call.confirm(payload);
      else if (text.trim()) call.text(text.trim());
      setInput("");
      return;
    }
    if (!current.botId || !text.trim() || busy) return;
    // a tapped button is used once: remove buttons from earlier bot turns
    setTurns((t) => t.map((x) => (x.buttons ? { ...x, buttons: undefined } : x)));
    setBusy(true);
    setError(null);
    setInput("");
    setTurns((t) => [...t, { role: "user", text }, { role: "bot", text: "" }]);
    const patchBot = (p: Partial<Turn>) => setTurns((t) => [...t.slice(0, -1), { ...t[t.length - 1], ...p }]);
    try {
      await streamSSE(`/bots/${current.botId}/playground/messages`, { text, conversation_id: conversationId, ...(payload ? { payload } : {}) }, (event, data) => {
        if (event === "session") setConversationId(data.conversation_id);
        else if (event === "token") setTurns((t) => [...t.slice(0, -1), { ...t[t.length - 1], text: t[t.length - 1].text + data.t, tool: null }]);
        else if (event === "tool") patchBot({ tool: data.status === "running" ? data.name : null });
        else if (event === "message") patchBot({ text: data.text, citations: data.citations, tool: null, buttons: data.buttons, record: data.record });
        else if (event === "debug") setDebug(data);
        else if (event === "error") setError(new Error(data.message));
      });
    } catch (e) {
      setError(e);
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
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Playground" subtitle="Chat with the saved draft (not the published version)." />
        <div className="flex items-center gap-3">
          <BotPicker current={current} />
          {call ? (
            <Button variant="danger" onClick={() => call.stop()}>{callState === "live" ? "● End call" : "Connecting…"}</Button>
          ) : (
            <Button variant="secondary" onClick={startCall} disabled={!current.botId}>🎙 Voice call</Button>
          )}
          <Button variant="secondary" onClick={reset}>Reset session</Button>
        </div>
      </div>
      {current.bot && (
        <div className="grid gap-4 lg:grid-cols-[1fr_360px]">
          <div className="flex h-[calc(100vh-220px)] min-h-96 flex-col rounded-lg border border-slate-200 bg-white">
            <div className="flex-1 space-y-3 overflow-y-auto p-4">
              {cfg?.greeting.en && (
                <div className="max-w-[80%] rounded-lg bg-slate-100 px-3 py-2 text-sm">{cfg.greeting.en}</div>
              )}
              {turns.length === 0 && cfg?.quick_replies.length ? (
                <div className="flex flex-wrap gap-2">
                  {cfg.quick_replies.map((q) => (
                    <button key={q.label} onClick={() => send(q.text || q.label)} className="rounded-full border border-indigo-200 px-3 py-1 text-xs text-indigo-700 hover:bg-indigo-50">
                      {q.label}
                    </button>
                  ))}
                </div>
              ) : null}
              {turns.map((t, i) => (
                <div key={i} className={t.role === "user" ? "flex justify-end" : ""}>
                  <div className={`max-w-[80%] rounded-lg px-3 py-2 text-sm ${t.role === "user" ? "bg-indigo-600 text-white" : "bg-slate-100 text-slate-800"}`}>
                    {t.voice && <span className="mr-1" title="Spoken">🎙</span>}{t.text ? <Rich text={t.text} /> : <span className="text-slate-400">{t.tool ? `Checking ${t.tool.replace(/_/g, " ")}…` : "…"}</span>}
                    {t.record?.ref_code && (
                      <div className="mt-2 rounded-lg border-2 border-dashed border-emerald-400 bg-white px-3 py-2 text-slate-800">
                        <div className="text-[11px] uppercase tracking-wide text-emerald-700">Token</div>
                        <div className="font-mono text-lg font-bold">{t.record.ref_code}</div>
                        <div className="mt-1 text-xs text-slate-500">
                          {(t.record.lines ?? Object.entries(t.record.fields).filter(([k]) => !k.startsWith("token")).slice(0, 5).map(([k, v]) => [k.replace(/_/g, " "), String(v)])).map(([k, v]) => `${k}: ${v}`).join(" · ")}
                        </div>
                      </div>
                    )}
                    {t.buttons && t.buttons.length > 0 && (
                      <div className="mt-2 flex gap-2">
                        {t.buttons.map((b) => (
                          <button key={b.payload} disabled={busy && !call} onClick={() => send(b.label, b.payload)}
                            className={`rounded-md px-3 py-1 text-xs font-medium ${b.payload.startsWith("confirm:") ? "bg-indigo-600 text-white hover:bg-indigo-700" : "bg-white text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50"}`}>
                            {b.label}
                          </button>
                        ))}
                      </div>
                    )}
                    {t.citations && t.citations.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {t.citations.map((c) => (
                          <span key={c.n} className="rounded bg-white px-1.5 py-0.5 text-[11px] text-slate-600 ring-1 ring-slate-200">
                            [{c.n}] {c.title}{c.page ? ` p.${c.page}` : ""}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
              <div ref={endRef} />
            </div>
            {(call || callNote) && (
              <div className={`border-t px-3 py-2 text-xs ${call ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-slate-200 bg-slate-50 text-slate-600"}`}>
                {call ? (callState === "live" ? `On a voice call with the draft (limit ${cfg?.voice?.max_minutes ?? 5} min). Speak now; typing also works. Say "yes" or tap Confirm to save a booking.` : "Connecting to Gemini Live…") : callNote}
              </div>
            )}
            <form onSubmit={submit} className="flex gap-2 border-t border-slate-200 p-3">
              <input
                className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
                value={input}
                maxLength={2000}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask something… (English, हिंदी or Hinglish)"
              />
              <Button type="submit" disabled={(busy && !call) || !input.trim()}>{busy ? "…" : "Send"}</Button>
            </form>
          </div>
          <aside className="h-[calc(100vh-220px)] min-h-96 overflow-y-auto rounded-lg border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-sm font-semibold text-slate-800">Debug trace</h2>
            <ErrorBox error={error} />
            <DebugPanel debug={debug} />
          </aside>
        </div>
      )}
    </div>
  );
}
