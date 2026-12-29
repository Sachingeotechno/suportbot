import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useAuth } from "../lib/auth";
import { AuthShell, LoginField, LoginInput } from "./Login";
import { TemplatePicker, type TemplateInfo } from "../components/TemplatePicker";
import { JourneyShell, PrimaryBtn, StepFoot, StepHead, type JourneyStep } from "../components/Journey";

type Template = TemplateInfo;

// Self-service sign-up, one page per step: (1) who you are, (2) your organization, (3) your first bot.
// The server creates the user, the organization (with this user as its admin) and the bot together,
// then Home takes over (decision 91).
export default function Signup() {
  const { signup } = useAuth();
  const navigate = useNavigate();
  const [options, setOptions] = useState<{ enabled: boolean; templates: Template[] } | null>(null);
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [f, setF] = useState({ full_name: "", email: "", password: "", org_name: "", bot_name: "", template: "" });
  const [botNameTouched, setBotNameTouched] = useState(false);
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ enabled: boolean; templates: Template[] }>("/auth/signup")
      .then((o) => { setOptions(o); if (o.templates[0]) setF((v) => (v.template ? v : { ...v, template: o.templates[0].key })); }).catch(() => setOptions({ enabled: true, templates: [] }));
  }, []);

  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((v) => ({ ...v, [k]: e.target.value }));

  function next(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setStep((v) => (v === 1 ? 2 : 3));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const out = await signup({ ...f, template: f.template || null });
      // Carry on with the bot's next steps (knowledge, test chat, publish, channel) in the New bot flow.
      navigate(`/bots/new?bot=${out.bot_id}`, { replace: true });
    } catch (err) {
      setError(err);
      if (err instanceof ApiError && (err.fields.email || err.fields.password || err.fields.full_name)) setStep(1);
      else if (err instanceof ApiError && err.fields.org_name) setStep(2);
    } finally {
      setBusy(false);
    }
  }

  const fieldErr = (k: string) => (error instanceof ApiError ? error.fields[k] : undefined);
  const errorText = error ? (error instanceof ApiError ? error.message : String(error)) : null;

  if (options && !options.enabled) {
    return (
      <AuthShell>
        <div className="m-auto w-full max-w-[380px] space-y-4 py-12">
          <h1 className="text-4xl font-medium tracking-tight">Sign-up is closed</h1>
          <p className="text-neutral-600">Ask your administrator to create an account for you.</p>
          <Link to="/login" className="inline-block font-medium underline underline-offset-4">Log in</Link>
        </div>
      </AuthShell>
    );
  }

  const cur: JourneyStep = step === 1 ? "Account" : step === 2 ? "Organization" : "Bot";
  return (
    <JourneyShell
      current={cur}
      wide={step === 3}
      done={{ Account: step > 1, Organization: step > 2 }}
      exit={<>Already have an account? <Link to="/login" className="font-medium text-black underline underline-offset-4">Log in</Link></>}
    >
      <form onSubmit={step < 3 ? next : submit}>
        {step === 1 && <StepHead step="Account" title="Create your account" text="Free to start. It takes about two minutes to have a bot running." />}
        {step === 2 && <StepHead step="Organization" title="Name your organization" text="Your business, school, clinic or office. You can invite your team in a moment." />}
        {step === 3 && <StepHead step="Bot" title="What should your bot do?" text="Pick the closest match. Templates come ready with forms, actions and sample answers. Everything stays editable." />}

        {errorText && <div role="alert" className="mb-4 border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{errorText}</div>}

        {step === 1 && (
          <div key="s1" className="mb-6 space-y-5">
            <LoginField label="Your name" error={fieldErr("full_name")}>
              <LoginInput autoComplete="name" autoFocus value={f.full_name} onChange={set("full_name")} minLength={2} required />
            </LoginField>
            <LoginField label="Work email" error={fieldErr("email")}>
              <LoginInput type="email" autoComplete="email" value={f.email} onChange={set("email")} required />
            </LoginField>
            <div className="relative">
              <LoginField label="Password" error={fieldErr("password")} hint="At least 8 characters.">
                <LoginInput type={showPw ? "text" : "password"} autoComplete="new-password" className="pr-16"
                            value={f.password} onChange={set("password")} minLength={8} required />
              </LoginField>
              <button type="button" onClick={() => setShowPw((v) => !v)}
                      className="absolute right-0 top-[26px] h-12 px-4 text-sm text-neutral-600 hover:text-black"
                      aria-label={showPw ? "Hide password" : "Show password"}>
                {showPw ? "Hide" : "Show"}
              </button>
            </div>
          </div>
        )}
        {step === 2 && (
          <div key="s2" className="mb-6">
            <LoginField label="Organization name" error={fieldErr("org_name")}>
              <LoginInput autoFocus value={f.org_name} minLength={2} required placeholder="City Care Hospital"
                          onChange={(e) => setF((v) => ({ ...v, org_name: e.target.value,
                            bot_name: botNameTouched ? v.bot_name : e.target.value ? `${e.target.value} Help Desk` : "" }))} />
            </LoginField>
          </div>
        )}
        {step === 3 && (
          <div key="s3" className="mb-6 space-y-5">
            <TemplatePicker templates={options?.templates ?? []} value={f.template} onChange={(k) => setF((v) => ({ ...v, template: k }))} />
            {fieldErr("template") && <span className="block text-sm text-red-700">{fieldErr("template")}</span>}
            <LoginField label="Bot name" error={fieldErr("bot_name")} hint="What customers see in the chat window.">
              <LoginInput value={f.bot_name} minLength={2} required
                          onChange={(e) => { setBotNameTouched(true); set("bot_name")(e); }} />
            </LoginField>
          </div>
        )}

        <PrimaryBtn type="submit" disabled={busy}>{step < 3 ? "Continue" : busy ? "Creating your bot…" : "Create my bot"}</PrimaryBtn>
        <StepFoot onBack={step > 1 ? () => setStep((v) => (v === 3 ? 2 : 1)) : undefined} />
      </form>
    </JourneyShell>
  );
}
