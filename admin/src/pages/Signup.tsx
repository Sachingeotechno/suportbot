import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useAuth } from "../lib/auth";
import { AuthShell, LoginField, LoginInput } from "./Login";

type Template = { key: string; name: string; description: string };

// Self-service sign-up in two short steps: (1) who you are, (2) your organization and first bot.
// The server creates the user, the organization (with this user as its admin) and the bot together.
export default function Signup() {
  const { signup } = useAuth();
  const navigate = useNavigate();
  const [options, setOptions] = useState<{ enabled: boolean; templates: Template[] } | null>(null);
  const [step, setStep] = useState<1 | 2>(1);
  const [f, setF] = useState({ full_name: "", email: "", password: "", org_name: "", bot_name: "", template: "" });
  const [botNameTouched, setBotNameTouched] = useState(false);
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ enabled: boolean; templates: Template[] }>("/auth/signup").then(setOptions).catch(() => setOptions({ enabled: true, templates: [] }));
  }, []);

  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((v) => ({ ...v, [k]: e.target.value }));

  function next(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setStep(2);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const out = await signup({ ...f, template: f.template || null });
      navigate(`/bots/${out.bot_id}`, { replace: true });
    } catch (err) {
      setError(err);
      if (err instanceof ApiError && (err.fields.email || err.fields.password || err.fields.full_name)) setStep(1);
    } finally {
      setBusy(false);
    }
  }

  const fieldErr = (k: string) => (error instanceof ApiError ? error.fields[k] : undefined);
  const errorText = error ? (error instanceof ApiError ? error.message : String(error)) : null;
  const choices: Template[] = [{ key: "", name: "Start blank", description: "An empty bot. Add your own answers, forms and actions." }, ...(options?.templates ?? [])];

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

  return (
    <AuthShell>
      <form onSubmit={step === 1 ? next : submit} className="m-auto w-full max-w-[420px] space-y-5 py-12">
        <div className="pb-3">
          <p className="mb-3 text-sm font-medium text-neutral-500">Step {step} of 2</p>
          <h1 className="text-4xl font-medium tracking-tight">{step === 1 ? "Create your account" : "Your organization and bot"}</h1>
          <p className="mt-2 text-neutral-600">
            {step === 1 ? "Free to start. You can invite your team later." : "You can change all of this later in the Bot builder."}
          </p>
        </div>

        {errorText && <div role="alert" className="border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{errorText}</div>}

        {step === 1 ? (
          <div key="step1" className="space-y-5">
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
        ) : (
          <div key="step2" className="space-y-5">
            <LoginField label="Organization name" error={fieldErr("org_name")} hint="Your business, school, clinic or office.">
              <LoginInput autoFocus value={f.org_name} minLength={2} required
                          onChange={(e) => setF((v) => ({ ...v, org_name: e.target.value,
                            bot_name: botNameTouched ? v.bot_name : e.target.value ? `${e.target.value} Help Desk` : "" }))} />
            </LoginField>
            <LoginField label="Bot name" error={fieldErr("bot_name")} hint="What customers see in the chat window.">
              <LoginInput value={f.bot_name} minLength={2} required
                          onChange={(e) => { setBotNameTouched(true); set("bot_name")(e); }} />
            </LoginField>
            <fieldset>
              <legend className="mb-1.5 block text-sm font-medium">Start from</legend>
              <div className="space-y-2">
                {choices.map((t) => (
                  <label key={t.key || "blank"}
                         className={`flex cursor-pointer gap-3 rounded-md border px-3.5 py-3 ${f.template === t.key ? "border-[#0b3327] bg-[#e6f2ec]" : "border-neutral-300 hover:border-neutral-500"}`}>
                    <input type="radio" name="template" value={t.key} checked={f.template === t.key} onChange={set("template")}
                           className="mt-1 accent-[#0b3327]" />
                    <span>
                      <span className="block font-medium">{t.name}</span>
                      <span className="block text-sm text-neutral-600">{t.description}</span>
                    </span>
                  </label>
                ))}
              </div>
              {fieldErr("template") && <span className="mt-1 block text-sm text-red-700">{fieldErr("template")}</span>}
            </fieldset>
          </div>
        )}

        <button type="submit" disabled={busy}
                className="h-12 w-full rounded-md bg-[#0b3327] font-medium text-white transition-colors hover:bg-[#1d5a48] disabled:opacity-60">
          {step === 1 ? "Continue" : busy ? "Creating your bot…" : "Create account and bot"}
        </button>

        {step === 2 ? (
          <button type="button" onClick={() => setStep(1)} className="py-2 text-sm text-neutral-600 hover:text-black">Back</button>
        ) : (
          <p className="pt-2 text-sm text-neutral-600">
            Already have an account?{" "}
            <Link to="/login" className="font-medium text-black underline underline-offset-4 hover:text-[#1d5a48]">Log in</Link>
          </p>
        )}
      </form>
    </AuthShell>
  );
}
