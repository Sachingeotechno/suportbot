import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useCreateBot, useCreateFromTemplate, usePublishBot, useSecrets, useTemplates } from "../api/hooks";
import type { Bot } from "../api/types";
import { ExitLink, JInput, JourneyShell, PrimaryBtn, StepFoot, StepHead } from "../components/Journey";
import { TemplatePicker } from "../components/TemplatePicker";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { LoginField } from "./Login";

// A new bot in three pages: what it should do → its name → what to do next.
const STEPS = ["What it does", "Name it", "Ready"] as const;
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
    setStep("Ready");
  }

  return (
    <JourneyShell<Step>
      steps={STEPS}
      current={step}
      done={{ "What it does": step !== "What it does", "Name it": step === "Ready" }}
      onJump={bot ? undefined : (s) => s !== "Ready" && setStep(s)}
      exit={<ExitLink to="/bots">{bot ? "Done" : "Cancel"}</ExitLink>}
      wide={step === "What it does"}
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

      {step === "Ready" && bot && <Ready bot={bot} onOpen={(to) => nav(to)} />}
    </JourneyShell>
  );
}

function Ready({ bot, onOpen }: { bot: Bot; onOpen: (to: string) => void }) {
  const publish = usePublishBot(bot.id);
  const live = !!publish.data;
  const items = [
    { n: 1, title: "Teach it about you", text: "Add your website pages, PDFs or questions & answers.", to: "/knowledge", cta: "Add knowledge" },
    { n: 2, title: "Try it out", text: "Chat with it and check the answers.", to: "/playground", cta: "Open test chat" },
    { n: 3, title: "Publish", text: "Make it available to customers.", cta: live ? "Published ✓" : publish.isPending ? "Publishing…" : "Publish now" },
    { n: 4, title: "Put it in front of customers", text: "Website chat, WhatsApp or a phone number.", to: "/channels", cta: "Open Channels" },
  ];
  return (
    <>
      <StepHead<Step> steps={STEPS} step="Ready" title={`${bot.name} is ready`} text="It is a draft, so customers can't see it yet. These are the next steps, in order." />
      <ol className="mb-6 space-y-3">
        {items.map((it) => (
          <li key={it.n} className="flex items-center gap-4 rounded-lg border border-neutral-200 p-4">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-100 text-sm font-semibold">{it.n}</span>
            <span className="min-w-0 flex-1">
              <span className="block font-medium">{it.title}</span>
              <span className="block text-sm text-neutral-600">{it.text}</span>
            </span>
            <button
              type="button"
              disabled={it.n === 3 && (live || publish.isPending)}
              onClick={() => (it.to ? onOpen(it.to) : publish.mutate(undefined))}
              className="whitespace-nowrap rounded-md border border-neutral-300 px-3 py-1.5 text-sm font-medium hover:border-neutral-500 disabled:opacity-60"
            >
              {it.cta}
            </button>
          </li>
        ))}
      </ol>
      {publish.error ? <p className="mb-4 text-sm text-red-700">{publish.error instanceof ApiError ? publish.error.message : String(publish.error)}</p> : null}
      <PrimaryBtn onClick={() => onOpen(`/bots/${bot.id}`)}>Open in the Bot builder</PrimaryBtn>
      <StepFoot onSkip={() => onOpen("/bots")} skipLabel="Back to my bots" />
    </>
  );
}
