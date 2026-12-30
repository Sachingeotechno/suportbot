import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useBot, useBotVersions, usePublishBot, useRollbackBot, useSecrets, useUpdateBot } from "../api/hooks";
import DeleteBotDialog from "../components/DeleteBotDialog";
import { DEFAULT_VOICE, type Bot, type BotConfig } from "../api/types";
import { Button, Card, ErrorBox, Field, fieldErr, Input, Notice, PageHeader, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { StatusBadge } from "./Bots";

const MODELS: Record<string, string> = {
  gemini: "gemini-2.5-flash",
  openai: "gpt-4.1-mini",
  anthropic: "claude-sonnet-5-5",
  fake: "fake-1",
};
const EMBED_MODELS: Record<string, string> = { gemini: "gemini-embedding-001", openai: "text-embedding-3-small", fake: "fake-embed" };

const textarea = "w-full rounded-md border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100";

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <Card title={title}>
      {hint && <p className="-mt-1 mb-3 text-xs text-slate-500">{hint}</p>}
      <div className="grid gap-4 sm:grid-cols-2">{children}</div>
    </Card>
  );
}

function Versions({ bot }: { bot: Bot }) {
  const versions = useBotVersions(bot.id);
  const rollback = useRollbackBot(bot.id);
  const { can } = useAuth();
  return (
    <Card title="Versions">
      <ErrorBox error={rollback.error} />
      {versions.data?.length === 0 && <p className="text-sm text-slate-500">Not published yet.</p>}
      <ul className="divide-y divide-slate-100 text-sm">
        {versions.data?.map((v) => (
          <li key={v.id} className="flex items-center justify-between py-2">
            <span>
              <span className="font-medium">v{v.version}</span>
              <span className="ml-2 text-slate-500">{new Date(v.published_at).toLocaleString()}</span>
              {v.is_live && <span className="ml-2 rounded bg-green-100 px-1.5 py-0.5 text-xs text-green-800">live</span>}
            </span>
            {!v.is_live && can("editor") && (
              <Button variant="ghost" onClick={() => confirm(`Publish a new version with v${v.version}'s settings?`) && rollback.mutate(v.version)}>
                Roll back to this
              </Button>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function BotBuilder() {
  const { botId } = useParams();
  const nav = useNavigate();
  const { can, orgId } = useAuth();
  const botQ = useBot(botId);
  const update = useUpdateBot(botId!);
  const publish = usePublishBot(botId!);
  const [deleting, setDeleting] = useState(false);
  const secrets = useSecrets(can("editor") ? orgId : null);
  const [name, setName] = useState("");
  const [cfg, setCfg] = useState<BotConfig | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (botQ.data) {
      setName(botQ.data.name);
      setCfg(botQ.data.draft_config);
    }
  }, [botQ.data]);

  if (botQ.error) return <ErrorBox error={botQ.error} />;
  if (!botQ.data || !cfg) return <p className="text-sm text-slate-500">Loading…</p>;
  const bot = botQ.data;
  const editable = can("editor");
  const dirty = name !== bot.name || JSON.stringify(cfg) !== JSON.stringify(bot.draft_config);
  const keySecrets = (secrets.data ?? []).filter((s) => s.kind === "llm_api_key");
  const voice = cfg?.voice ?? DEFAULT_VOICE;

  function set<K extends keyof BotConfig>(k: K, v: BotConfig[K]) {
    setCfg((c) => (c ? { ...c, [k]: v } : c));
  }
  function setIn<K extends "llm" | "embedding" | "rag" | "handoff" | "voice">(k: K, patch: Partial<NonNullable<BotConfig[K]>>) {
    setCfg((c) => (c ? { ...c, [k]: { ...(k === "voice" ? DEFAULT_VOICE : {}), ...c[k], ...patch } } : c));
  }

  async function save() {
    const embChanged =
      cfg!.embedding.provider !== bot.draft_config.embedding.provider ||
      cfg!.embedding.model !== bot.draft_config.embedding.model ||
      cfg!.rag.chunk_size !== bot.draft_config.rag.chunk_size ||
      cfg!.rag.chunk_overlap !== bot.draft_config.rag.chunk_overlap;
    if (embChanged && !confirm("Embedding or chunk settings changed: every knowledge source will be re-indexed. Continue?")) return;
    await update.mutateAsync({ name, config: cfg! });
    setNotice(embChanged ? "Draft saved. Knowledge sources are re-indexing." : "Draft saved. Publish to make it live.");
  }

  const err = (k: string) => fieldErr(update.error, k);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <PageHeader title={bot.name} subtitle={`/${bot.slug} · ${bot.published_version ? `live v${bot.published_version}` : "never published"}`} />
        <div className="flex items-center gap-2">
          <StatusBadge status={bot.status} />
          <Link to="/knowledge" className="text-sm text-indigo-700 hover:underline">Knowledge</Link>
          <Link to="/playground" className="text-sm text-indigo-700 hover:underline">Playground</Link>
          {editable && (
            <>
              <Button variant="secondary" disabled={!dirty || update.isPending} onClick={save}>Save draft</Button>
              <Button
                disabled={dirty || publish.isPending || (!bot.has_unpublished_changes && !!bot.published_version)}
                title={dirty ? "Save the draft first" : undefined}
                onClick={async () => {
                  const v = await publish.mutateAsync(undefined);
                  setNotice(`Published v${v.version}. New chats use it; live chats keep their version.`);
                }}
              >
                Publish
              </Button>
            </>
          )}
        </div>
      </div>
      {notice && <Notice onClose={() => setNotice(null)}>{notice}</Notice>}
      {editable && (() => {
        const missing = [
          cfg.llm.provider !== "fake" && !cfg.llm.api_key_secret && "Language model",
          cfg.embedding.provider !== "fake" && !cfg.embedding.api_key_secret &&
            !(cfg.embedding.provider === cfg.llm.provider && cfg.llm.api_key_secret) && "Knowledge retrieval",
        ].filter(Boolean);
        return missing.length ? (
          <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            No API key selected for: {missing.join(", ")}. Choose a secret in that section
            {keySecrets.length ? "" : " (add one first under Settings → Secrets, kind LLM API key)"}, or the bot will only work if a platform default key is set.
          </div>
        ) : null;
      })()}
      <ErrorBox error={update.error || publish.error} />

      <fieldset disabled={!editable} className="space-y-5">
        <Section title="Identity">
          <Field label="Name" error={err("name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Avatar URL" error={err("config.avatar_url")}><Input value={cfg.avatar_url ?? ""} onChange={(e) => set("avatar_url", e.target.value || null)} /></Field>
          <Field label="Persona" error={err("config.persona")}>
            <textarea className={textarea} rows={3} value={cfg.persona} onChange={(e) => set("persona", e.target.value)} placeholder="Asha, a warm and patient help-desk assistant" />
          </Field>
          <Field label="Tone"><Input value={cfg.tone} onChange={(e) => set("tone", e.target.value)} /></Field>
        </Section>

        <Card title="System prompt">
          <p className="-mt-1 mb-2 text-xs text-slate-500">
            Your instructions for the bot. Variables: {"{{org_name}}"}, {"{{bot_name}}"}, {"{{today}}"}. Platform rules (grounding, confirmation, safety) are always added automatically.
          </p>
          <textarea className={`${textarea} font-mono`} rows={8} value={cfg.system_prompt} onChange={(e) => set("system_prompt", e.target.value)} />
          <div className="mt-3">
            <Field label="Disclaimer (appended to every prompt)" error={err("config.disclaimer")}>
              <Input value={cfg.disclaimer} onChange={(e) => set("disclaimer", e.target.value)} placeholder="This bot does not give medical advice. In an emergency call 108." />
            </Field>
          </div>
        </Card>

        <Section title="Conversation">
          <Field label="Greeting (English)"><Input value={cfg.greeting.en ?? ""} onChange={(e) => set("greeting", { ...cfg.greeting, en: e.target.value })} /></Field>
          <Field label="Greeting (हिंदी)"><Input value={cfg.greeting.hi ?? ""} onChange={(e) => set("greeting", { ...cfg.greeting, hi: e.target.value })} /></Field>
          <Field label="Quick replies (one per line)">
            <textarea
              className={textarea}
              rows={3}
              value={cfg.quick_replies.map((q) => q.label).join("\n")}
              onChange={(e) => set("quick_replies", e.target.value.split("\n").filter((l) => l.trim()).slice(0, 8).map((label) => ({ label: label.slice(0, 40) })))}
            />
          </Field>
          <Field label="Fallback message (shown when the bot cannot reply)" error={err("config.fallback_message")}>
            <textarea className={textarea} rows={3} value={cfg.fallback_message} onChange={(e) => set("fallback_message", e.target.value)} />
          </Field>
          <Field label="Languages">
            <div className="flex gap-4 pt-1 text-sm">
              {(["en", "hi", "auto"] as const).map((l) => (
                <label key={l} className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={cfg.languages.includes(l)}
                    onChange={(e) => set("languages", e.target.checked ? [...cfg.languages, l] : cfg.languages.filter((x) => x !== l))}
                  />
                  {{ en: "English", hi: "हिंदी", auto: "Auto-detect" }[l]}
                </label>
              ))}
            </div>
          </Field>
          <Field label="Timezone" error={err("config.timezone")}><Input value={cfg.timezone} onChange={(e) => set("timezone", e.target.value)} /></Field>
        </Section>

        <Section title="Language model" hint="The API key comes from Settings → Secrets (kind: LLM API key).">
          <Field label="Provider">
            <Select value={cfg.llm.provider} onChange={(e) => setIn("llm", { provider: e.target.value as BotConfig["llm"]["provider"], model: MODELS[e.target.value] })}>
              <option value="gemini">Google Gemini</option>
              <option value="openai">OpenAI</option>
              <option value="anthropic">Anthropic</option>
              <option value="fake">Offline test model</option>
            </Select>
          </Field>
          <Field label="Model" error={err("config.llm.model")}><Input value={cfg.llm.model} onChange={(e) => setIn("llm", { model: e.target.value })} /></Field>
          <Field label="API key secret">
            <Select value={cfg.llm.api_key_secret ?? ""} onChange={(e) => setIn("llm", { api_key_secret: e.target.value || null })}>
              <option value="">Platform default</option>
              {keySecrets.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
            </Select>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Temperature" error={err("config.llm.temperature")}>
              <Input type="number" step="0.1" min={0} max={2} value={cfg.llm.temperature} onChange={(e) => setIn("llm", { temperature: Number(e.target.value) })} />
            </Field>
            <Field label="Max tokens" error={err("config.llm.max_tokens")}>
              <Input type="number" min={64} max={8192} value={cfg.llm.max_tokens} onChange={(e) => setIn("llm", { max_tokens: Number(e.target.value) })} />
            </Field>
          </div>
        </Section>

        <Section title="Knowledge retrieval" hint="Changing the embedding model or chunk sizes re-indexes every source of this bot.">
          <Field label="Embedding provider">
            <Select value={cfg.embedding.provider} onChange={(e) => setIn("embedding", { provider: e.target.value as BotConfig["embedding"]["provider"], model: EMBED_MODELS[e.target.value] })}>
              <option value="gemini">Google Gemini</option>
              <option value="openai">OpenAI</option>
              <option value="fake">Offline test embeddings</option>
            </Select>
          </Field>
          <Field label="Embedding model"><Input value={cfg.embedding.model} onChange={(e) => setIn("embedding", { model: e.target.value })} /></Field>
          <Field label="Embedding key secret">
            <Select value={cfg.embedding.api_key_secret ?? ""} onChange={(e) => setIn("embedding", { api_key_secret: e.target.value || null })}>
              <option value="">Same as language model / platform default</option>
              {keySecrets.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
            </Select>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Top K" error={err("config.rag.top_k")}><Input type="number" min={1} max={20} value={cfg.rag.top_k} onChange={(e) => setIn("rag", { top_k: Number(e.target.value) })} /></Field>
            <Field label="Min score" error={err("config.rag.min_score")}><Input type="number" step="0.05" min={0} max={1} value={cfg.rag.min_score} onChange={(e) => setIn("rag", { min_score: Number(e.target.value) })} /></Field>
            <Field label="Chunk size (tokens)" error={err("config.rag.chunk_size")}><Input type="number" min={100} max={2000} value={cfg.rag.chunk_size} onChange={(e) => setIn("rag", { chunk_size: Number(e.target.value) })} /></Field>
            <Field label="Overlap (tokens)" error={err("config")}><Input type="number" min={0} max={500} value={cfg.rag.chunk_overlap} onChange={(e) => setIn("rag", { chunk_overlap: Number(e.target.value) })} /></Field>
          </div>
        </Section>

        <Section title="Human handoff" hint="Live takeover arrives in phase 5; the contact is already used when the bot cannot help.">
          <Field label="Contact shown when the bot cannot help"><Input value={cfg.handoff.contact ?? ""} onChange={(e) => setIn("handoff", { contact: e.target.value || null })} placeholder="the help desk at 0612-2200000" /></Field>
          <Field label="Business hours"><Input value={cfg.handoff.business_hours ?? ""} onChange={(e) => setIn("handoff", { business_hours: e.target.value || null })} placeholder="Mon–Sat 9:00–17:00" /></Field>
        </Section>

        <Section title="Voice calls" hint="Visitors tap the microphone in the chat and talk to the bot in real time (Gemini Live). Try it in the Playground first; it works there even before you turn it on.">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={voice.enabled} onChange={(e) => setIn("voice", { enabled: e.target.checked })} />
            Let visitors talk to the bot (shows a microphone button in the chat after you publish)
          </label>
          <Field label="Gemini Live model" error={err("config.voice.model")}>
            <Input value={voice.model} onChange={(e) => setIn("voice", { model: e.target.value })} placeholder="gemini-4-live" />
          </Field>
          <Field label="Voice (optional)" error={err("config.voice.voice_name")}>
            <Input value={voice.voice_name ?? ""} onChange={(e) => setIn("voice", { voice_name: e.target.value || null })} placeholder="Default voice, or a preset name such as Kore or Puck" />
          </Field>
          <Field label="Longest call (minutes)" error={err("config.voice.max_minutes")}>
            <Input type="number" min={1} max={15} value={voice.max_minutes} onChange={(e) => setIn("voice", { max_minutes: Number(e.target.value) })} />
          </Field>
          <Field label="Gemini key secret">
            <Select value={voice.api_key_secret ?? ""} onChange={(e) => setIn("voice", { api_key_secret: e.target.value || null })}>
              <option value="">{cfg.llm.provider === "gemini" ? "Same as language model" : "Platform default Gemini key"}</option>
              {keySecrets.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
            </Select>
          </Field>
          <Field label="First sentence on a call (optional)" error={err("config.voice.greeting")}>
            <Input value={voice.greeting ?? ""} maxLength={300} onChange={(e) => setIn("voice", { greeting: e.target.value || null })}
              placeholder="Empty = a short greeting. Example: Welcome to our clinic. Do you want to book or ask a question?" />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={!!voice.end_call} onChange={(e) => setIn("voice", { end_call: e.target.checked })} />
            Let the bot end the call itself after it says goodbye
          </label>
          <Field label="When the caller says nothing (seconds)" error={err("config.voice.silence_seconds")}>
            <Input type="number" min={5} max={60} value={voice.silence_seconds ?? ""} disabled={!voice.end_call}
              onChange={(e) => setIn("voice", { silence_seconds: e.target.value ? Number(e.target.value) : null })}
              placeholder={voice.end_call ? "Empty = keep waiting. Example: 8 (asks once more, then ends the call)" : "Turn on ending the call first"} />
          </Field>
          <Field label="Caller's mobile number on phone calls">
            <Select value={voice.caller_number ?? "confirm"} onChange={(e) => setIn("voice", { caller_number: e.target.value as "confirm" | "use" })}>
              <option value="confirm">Ask "Shall I use the number you are calling from?"</option>
              <option value="use">Use the calling number without asking</option>
            </Select>
          </Field>
          <p className="text-xs text-slate-500">The bot uses the same knowledge, lists and actions as in chat. Bookings are saved only after the caller says "yes" or taps Confirm. Calls count towards the monthly token budget.</p>
        </Section>
      </fieldset>

      <Versions bot={bot} />
      {editable && (
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-white px-5 py-4">
          <div>
            <h2 className="text-[15px] font-semibold text-ink">Delete this bot</h2>
            <p className="text-sm text-slate-500">Removes its knowledge, records, conversations and channels for good. To stop it for a while, pause it instead.</p>
          </div>
          <Button variant="danger" onClick={() => setDeleting(true)}>Delete bot</Button>
        </section>
      )}
      {deleting && <DeleteBotDialog bot={bot} onClose={() => setDeleting(false)} onDeleted={() => nav("/bots")} />}
    </div>
  );
}
