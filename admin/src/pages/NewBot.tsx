import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { useBot, useCreateBot, useCreateFromTemplate, useCreateKey, useKnowledge, usePublishBot, useSecrets, useTemplates, useUpdateBot } from "../api/hooks";
import type { Bot } from "../api/types";
import { Choice, ExitLink, JInput, JourneyShell, PrimaryBtn, StepFoot, StepHead } from "../components/Journey";
import { MiniChat } from "../components/MiniChat";
import { TemplatePicker } from "../components/TemplatePicker";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { Copy, PhoneCard, WhatsAppCard } from "./Channels";
import { AddSources } from "./Knowledge";
import { LoginField } from "./Login";

// A new bot, one page per step: what it should do → its name → knowledge → test chat → publish → channel.
// Every step after "Name it" works on the bot just created, inside this flow; the full pages are for editing later.
const STEPS = ["What it does", "Name it", "Add knowledge", "Try it", "Publish", "Go live"] as const;
const AFTER = STEPS.indexOf("Add knowledge");
type Step = (typeof STEPS)[number];

const slugify = (s: string) => s.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60);

export default function NewBot() {
  const { orgId, can } = useAuth();
  const nav = useNavigate();
  const templates = useTemplates(orgId);
  const secrets = useSecrets(orgId);
  const llmKeys = (secrets.data ?? []).filter((s) => s.kind === "llm_api_key");
  const fromTpl = useCreateFromTemplate();
  const blank = useCreateBot();
  const { setBotId } = useCurrentBot();

  const [step, setStep] = useState<Step>("What it does");
  const [key, setKey] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [secret, setSecret] = useState("");
  const [sample, setSample] = useState(true);
  const [bot, setBot] = useState<Bot | null>(null);

  // ?bot=<id> resumes at "Add knowledge" for a bot that already exists (sign-up creates the bot, then comes here).
  const [params] = useSearchParams();
  const resume = useBot(params.get("bot") ?? undefined);
  useEffect(() => {
    if (resume.data && !bot) { setBot(resume.data); setBotId(resume.data.id); setStep("Add knowledge"); }
  }, [resume.data, bot, setBotId]);
  useEffect(() => { if (key === null && templates.data?.length) setKey(templates.data[0].key); }, [templates.data, key]);
  useEffect(() => { if (!secret && llmKeys.length) setSecret(llmKeys[0].name); }, [llmKeys, secret]);

  if (!orgId) return <div className="p-10 text-sm">Choose an organization first, or <Link className="underline" to="/orgs/new">create one</Link>.</div>;
  if (!can("editor")) return <div className="p-10 text-sm">Only editors and admins can create bots. <Link className="underline" to="/">Back</Link></div>;

  const tpl = templates.data?.find((t) => t.key === key);
  const err = fromTpl.error || blank.error;
  const errText = err ? (err instanceof ApiError ? err.message : String(err)) : null;
  const busy = fromTpl.isPending || blank.isPending;

  async function create(e: FormEvent) {
    e.preventDefault();
    const n = name.trim();
    let b: Bot;
    if (key) {
      const pick = secret ? { api_key_secret: secret } : {};
      b = await fromTpl.mutateAsync({
        key, name: n || undefined, slug: n ? slugify(n) : undefined, sample_data: sample,
        config: { llm: { provider: "gemini", ...pick }, embedding: { provider: "gemini", ...pick } },
      });
    } else {
      b = await blank.mutateAsync({ name: n, slug: slugify(n) });
    }
    setBot(b);
    setBotId(b.id);
    setStep("Add knowledge");
  }

  const at = STEPS.indexOf(step);
  const go = (to: Step) => setStep(to);
  return (
    <JourneyShell<Step>
      steps={STEPS}
      current={step}
      done={Object.fromEntries(STEPS.map((s, i) => [s, i < at])) as Partial<Record<Step, boolean>>}
      onJump={(s) => (bot ? STEPS.indexOf(s) >= AFTER && setStep(s) : STEPS.indexOf(s) < AFTER && setStep(s))}
      exit={<ExitLink to="/bots">{bot ? "Finish later" : "Cancel"}</ExitLink>}
      wide={step === "What it does" || step === "Try it" || step === "Go live" || step === "Add knowledge"}
    >
      {step === "What it does" && (
        <>
          <StepHead<Step> steps={STEPS} step="What it does" title="What should your bot do?" text="Pick the closest match. It comes ready with forms, actions and sample answers, and you can change everything later." />
          {templates.isLoading ? <p className="text-sm text-neutral-500">Loading…</p> : (
            <TemplatePicker templates={templates.data ?? []} value={key ?? ""} onChange={setKey} />
          )}
          <div className="mt-6 max-w-[520px]"><PrimaryBtn onClick={() => setStep("Name it")} disabled={key === null}>Continue</PrimaryBtn></div>
        </>
      )}

      {step === "Name it" && (
        <form onSubmit={create}>
          <StepHead<Step> steps={STEPS} step="Name it" title="Name your bot" text={tpl ? <>Starting from <b>{tpl.name}</b>.</> : "Starting from scratch."} />
          {errText && <div role="alert" className="mb-4 border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{errText}</div>}
          <div className="mb-5">
            <LoginField label={key ? "Bot name (optional)" : "Bot name"} hint="Customers see this in the chat window." error={err instanceof ApiError ? err.fields.name || err.fields.slug : undefined}>
              <JInput autoFocus value={name} onChange={(e) => setName(e.target.value)} required={!key} minLength={2} placeholder={tpl?.name ?? "Asha – Help Desk"} />
            </LoginField>
          </div>
          {key && (
            <>
              <div className="mb-5">
                <LoginField label="AI model key" hint={llmKeys.length ? "Which saved key this bot uses." : undefined}>
                  {llmKeys.length ? (
                    <select className="h-12 w-full rounded-md border border-neutral-400 bg-white px-3 text-base" value={secret} onChange={(e) => setSecret(e.target.value)}>
                      {llmKeys.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
                    </select>
                  ) : (
                    <span className="block rounded-md border border-neutral-200 bg-neutral-50 px-3.5 py-3 text-sm text-neutral-700">
                      No key saved yet. {can("org_admin") ? <Link className="underline" to="/secrets">Add one under API keys & secrets</Link> : "Ask your organization admin to add one"}; until then the bot answers with its fallback message.
                    </span>
                  )}
                </LoginField>
              </div>
              <label className="mb-6 flex items-start gap-3 rounded-md border border-neutral-200 px-3.5 py-3 text-sm">
                <input type="checkbox" className="mt-0.5 accent-[#0b3327]" checked={sample} onChange={(e) => setSample(e.target.checked)} />
                <span><span className="font-medium">Add sample data</span><span className="block text-neutral-600">Example records so you can try it straight away. Edit or delete them later under Records.</span></span>
              </label>
            </>
          )}
          <PrimaryBtn type="submit" disabled={busy}>{busy ? "Creating…" : "Create bot"}</PrimaryBtn>
          <StepFoot onBack={() => setStep("What it does")} />
        </form>
      )}

      {step === "Add knowledge" && bot && <Knowledge bot={bot} setBot={setBot} next={() => go("Try it")} />}
      {step === "Try it" && bot && (
        <>
          <StepHead<Step> steps={STEPS} step="Try it" title="Try it out" text="Chat with the draft as a customer would. Nothing here is shown to customers." />
          <AiKey bot={bot} onChange={setBot} />
          <MiniChat bot={bot} />
          <div className="mt-6 max-w-[520px]"><PrimaryBtn onClick={() => go("Publish")}>Looks good, continue</PrimaryBtn></div>
          <StepFoot onBack={() => go("Add knowledge")} />
        </>
      )}
      {step === "Publish" && bot && <Publish bot={bot} back={() => go("Try it")} next={() => go("Go live")} />}
      {step === "Go live" && bot && <GoLive bot={bot} back={() => go("Publish")} finish={() => nav("/overview")} edit={() => nav(`/bots/${bot.id}`)} />}
    </JourneyShell>
  );
}

/** Without an AI key the bot can't answer or index anything; sign-up never asks for one, so ask here. */
function AiKey({ bot, onChange }: { bot: Bot; onChange: (b: Bot) => void }) {
  const { orgId, can } = useAuth();
  const secrets = useSecrets(orgId);
  const update = useUpdateBot(bot.id);
  const qc = useQueryClient();
  const keys = (secrets.data ?? []).filter((s) => s.kind === "llm_api_key");
  const [pick, setPick] = useState("");
  if (bot.draft_config.llm?.api_key_secret || secrets.isLoading) return null;
  const chosen = pick || keys[0]?.name || "";
  async function use() {
    onChange(await update.mutateAsync({ config: { llm: { ...bot.draft_config.llm, api_key_secret: chosen }, embedding: { ...bot.draft_config.embedding, api_key_secret: chosen } } }));
    await qc.invalidateQueries({ queryKey: ["knowledge", bot.id] }); // failed sources are re-queued by the server
  }
  return (
    <div className="mb-6 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <p className="font-medium">This bot has no AI key yet, so it can't answer or read your knowledge.</p>
      {keys.length ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <select className="h-9 rounded-md border border-amber-300 bg-white px-2" value={chosen} onChange={(e) => setPick(e.target.value)}>
            {keys.map((k) => <option key={k.id} value={k.name}>{k.name}</option>)}
          </select>
          <button type="button" onClick={use} disabled={update.isPending} className="h-9 rounded-md bg-[#0b3327] px-3 font-medium text-white disabled:opacity-60">{update.isPending ? "Saving…" : "Use this key"}</button>
          {update.error ? <span className="text-red-700">{update.error instanceof ApiError ? update.error.message : String(update.error)}</span> : null}
        </div>
      ) : can("org_admin") ? (
        <p className="mt-1">Add your Gemini key (kind <b>llm_api_key</b>) on <a className="underline" href="/secrets" target="_blank" rel="noreferrer">API keys &amp; secrets</a> (opens in a new tab), then come back here and choose it.{" "}
          <button type="button" onClick={() => secrets.refetch()} className="font-medium underline">{secrets.isFetching ? "Checking…" : "I've added it"}</button></p>
      ) : (
        <p className="mt-1">Ask your organization admin to add an AI key, then choose it here.</p>
      )}
    </div>
  );
}

function Knowledge({ bot, setBot, next }: { bot: Bot; setBot: (b: Bot) => void; next: () => void }) {
  const sources = useKnowledge(bot.id);
  const list = sources.data ?? [];
  const working = list.some((s) => s.status === "queued" || s.status === "processing");
  const badge: Record<string, string> = { ready: "bg-emerald-100 text-emerald-800", failed: "bg-red-100 text-red-800" };
  return (
    <>
      <StepHead<Step> steps={STEPS} step="Add knowledge" title={`Teach ${bot.name} about you`} text="Add your website pages, PDFs or questions & answers. The bot answers only from these." />
      <AiKey bot={bot} onChange={setBot} />
      <AddSources botId={bot.id} />
      <div className="mt-5 rounded-lg border border-neutral-200">
        <div className="border-b border-neutral-200 px-4 py-2.5 text-sm font-medium">Added so far ({list.length})</div>
        {list.length === 0 ? <p className="px-4 py-4 text-sm text-neutral-500">Nothing yet. You can also add knowledge later.</p> : (
          <ul className="divide-y divide-neutral-100">
            {list.map((s) => (
              <li key={s.id} className="flex items-start gap-3 px-4 py-2.5 text-sm">
                <span className="w-10 shrink-0 text-xs uppercase text-neutral-500">{s.kind}</span>
                <span className="min-w-0 flex-1"><span className="block truncate">{s.title}</span>{s.error && <span className="block break-words text-xs text-red-700">{s.error}</span>}</span>
                <span className={`rounded px-2 py-0.5 text-xs ${badge[s.status] ?? "bg-amber-100 text-amber-800"}`}>{s.status}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="mt-6 max-w-[520px]">
        <PrimaryBtn onClick={next}>{working ? "Continue (indexing finishes in the background)" : "Continue"}</PrimaryBtn>
        <StepFoot onSkip={next} />
      </div>
    </>
  );
}

function Publish({ bot, back, next }: { bot: Bot; back: () => void; next: () => void }) {
  const publish = usePublishBot(bot.id);
  const done = !!publish.data || bot.status === "live";
  return (
    <>
      <StepHead<Step> steps={STEPS} step="Publish" title="Publish it"
        text={done ? "Published. Customers now get this version; later changes stay in the draft until you publish again." : "Right now it is a draft that only you can see. Publishing makes this version available to customers."} />
      {publish.error ? <div role="alert" className="mb-4 border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{publish.error instanceof ApiError ? publish.error.message : String(publish.error)}</div> : null}
      {done ? (
        <>
          <div className="mb-5 rounded-md border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">✓ Published{publish.data ? ` as version ${publish.data.version}` : ""}.</div>
          <PrimaryBtn onClick={next}>Continue</PrimaryBtn>
        </>
      ) : (
        <PrimaryBtn onClick={() => publish.mutate(undefined)} disabled={publish.isPending}>{publish.isPending ? "Publishing…" : "Publish now"}</PrimaryBtn>
      )}
      <StepFoot onBack={back} onSkip={done ? undefined : next} skipLabel="Publish later" />
    </>
  );
}

type Channel = "web" | "whatsapp" | "phone";

function GoLive({ bot, back, finish, edit }: { bot: Bot; back: () => void; finish: () => void; edit: () => void }) {
  const [ch, setCh] = useState<Channel>("web");
  const create = useCreateKey(bot.id);
  const key = create.data?.key;
  const base = window.location.origin;
  const embed = `<script src="${base}/widget.js" data-bot="${bot.slug}" data-key="${key ?? "pk_live_…"}" async></script>`;
  const page = `${base}/c/${bot.slug}?k=${key ?? "pk_live_…"}`;
  return (
    <>
      <StepHead<Step> steps={STEPS} step="Go live" title="Put it in front of customers" text="Choose where customers reach the bot. You can add the others later under Channels." />
      <div className="mb-5 grid gap-3 sm:grid-cols-3">
        <Choice selected={ch === "web"} onClick={() => setCh("web")} title="Website chat" text="A chat bubble on your site, or a chat page link" />
        <Choice selected={ch === "whatsapp"} onClick={() => setCh("whatsapp")} title="WhatsApp" text="Your WhatsApp Business number" />
        <Choice selected={ch === "phone"} onClick={() => setCh("phone")} title="Phone number" text="Twilio, Plivo or Smartping calls" />
      </div>
      {ch === "web" && (
        <div className="rounded-lg border border-neutral-200 p-4 text-sm">
          {!key ? (
            <>
              <p className="mb-3 text-neutral-700">Create a website key to get the code to paste on your site. The key is shown only once.</p>
              {create.error ? <p className="mb-3 text-red-700">{create.error instanceof ApiError ? create.error.message : String(create.error)}</p> : null}
              <button type="button" disabled={create.isPending} onClick={() => create.mutate({ kind: "public_widget", allowed_origins: [] })}
                className="rounded-md bg-[#0b3327] px-4 py-2 font-medium text-white disabled:opacity-60">{create.isPending ? "Creating…" : "Create website key"}</button>
            </>
          ) : (
            <>
              <p className="mb-2 text-neutral-700">Paste this before <code>&lt;/body&gt;</code> on every page where the chat should appear:</p>
              <div className="flex items-start gap-2"><pre className="flex-1 overflow-x-auto rounded bg-neutral-900 p-3 text-xs text-neutral-100">{embed}</pre><Copy text={embed} /></div>
              <p className="mb-2 mt-4 text-neutral-700">Or share this chat page link (for QR codes and messages):</p>
              <div className="flex items-start gap-2"><pre className="flex-1 overflow-x-auto rounded bg-neutral-100 p-3 text-xs">{page}</pre><Copy text={page} /></div>
              <p className="mt-3 text-xs text-neutral-500">To allow only your own websites, add them to this key later under Channels → Keys and allowed websites.</p>
            </>
          )}
        </div>
      )}
      {ch === "whatsapp" && <WhatsAppCard botId={bot.id} />}
      {ch === "phone" && <PhoneCard botId={bot.id} />}
      <div className="mt-6 max-w-[520px]">
        <PrimaryBtn onClick={finish}>Finish</PrimaryBtn>
        <StepFoot onBack={back} onSkip={edit} skipLabel="Open in the Bot builder" />
      </div>
    </>
  );
}
