import { useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "../lib/auth";

// Sign-in screen (and the AuthShell frame shared with Sign up), styled like the public landing page (landing/): deep green and white, with the
// landing video on the left. Logic is unchanged: email + password, then a TOTP code
// when the server answers totp_required.
export default function Login() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [needCode, setNeedCode] = useState(false);
  const [code, setCode] = useState("");
  const [forgot, setForgot] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password, needCode ? code : undefined);
    } catch (err) {
      if (err instanceof ApiError && err.code === "totp_required") {
        setNeedCode(true);
        return;
      }
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const errorText = error ? (error instanceof ApiError ? error.message : String(error)) : null;

  return (
    <AuthShell>
        <form onSubmit={submit} className="m-auto w-full max-w-[380px] space-y-5 py-12">
          <div className="pb-3">
            <h1 className="text-4xl font-medium tracking-tight">{needCode ? "Enter your code" : "Log in"}</h1>
            {needCode && <p className="mt-2 text-neutral-600">Open your authenticator app and type the 6-digit code.</p>}
          </div>

          {errorText && (
            <div role="alert" className="border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{errorText}</div>
          )}

          {needCode ? (
            <LoginField label="6-digit code">
              <LoginInput inputMode="numeric" autoComplete="one-time-code" maxLength={8} value={code} autoFocus
                          className="text-xl tracking-[0.3em]"
                          onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} required />
            </LoginField>
          ) : (
            <>
              <LoginField label="Email">
                <LoginInput type="email" autoComplete="username" autoFocus
                            value={email} onChange={(e) => setEmail(e.target.value)} required />
              </LoginField>
              <div className="relative">
                <LoginField label="Password">
                  <LoginInput type={showPw ? "text" : "password"} autoComplete="current-password"
                              className="pr-16" value={password} onChange={(e) => setPassword(e.target.value)} required />
                </LoginField>
                <button type="button" onClick={() => setShowPw((v) => !v)}
                        className="absolute bottom-0 right-0 h-12 px-4 text-sm text-neutral-600 hover:text-black"
                        aria-label={showPw ? "Hide password" : "Show password"}>
                  {showPw ? "Hide" : "Show"}
                </button>
              </div>
              <div className="-mt-2 text-right">
                <button type="button" onClick={() => setForgot((v) => !v)} aria-expanded={forgot}
                        className="text-sm text-neutral-600 underline-offset-4 hover:text-black hover:underline">
                  Forgot password?
                </button>
              </div>
              {forgot && (
                <div className="rounded-md border border-neutral-200 bg-neutral-50 px-4 py-3 text-sm text-neutral-700">
                  <p className="font-medium text-neutral-900">Ask your organization admin for a new password.</p>
                  <p className="mt-1">They open <b>Team &amp; roles</b>, find you under Members and choose <b>Reset password</b>. You get a
                    temporary password to sign in with, then set your own under <b>My account</b>.</p>
                  <p className="mt-1">If you are the organization admin, ask the platform administrator: they can reset it from <b>All users</b>.</p>
                </div>
              )}
            </>
          )}

          <button type="submit" disabled={busy}
                  className="h-12 w-full rounded-md bg-[#0b3327] font-medium text-white transition-colors hover:bg-[#1d5a48] disabled:opacity-60">
            {busy ? "Logging in…" : "Log in"}
          </button>

          {needCode && (
            <button type="button" onClick={() => { setNeedCode(false); setCode(""); setError(null); }}
                    className="py-2 text-sm text-neutral-600 hover:text-black">
              Use a different account
            </button>
          )}

          {!needCode && (
            <p className="pt-2 text-sm text-neutral-600">
              New to SupportBot?{" "}
              <Link to="/signup" className="font-medium text-black underline underline-offset-4 hover:text-[#1d5a48]">Create an account</Link>
            </p>
          )}
        </form>
    </AuthShell>
  );
}

/** Split screen shared by Log in and Sign up: green video panel left, white form area right. */
export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <div className="sb-login flex min-h-screen bg-white text-neutral-900">
      <div className="relative hidden w-1/2 overflow-hidden bg-[#0b3327] lg:block">
        <video
          className="absolute inset-0 h-full w-full object-cover opacity-60 mix-blend-screen"
          src="/landing/media/hero-mono.mp4"
          poster="/landing/media/hero-mono.jpg"
          autoPlay={!reduceMotion} muted loop playsInline aria-hidden="true"
        />
        <a href="/" className="absolute left-8 top-5 text-xl font-bold tracking-tight text-white">SupportBot</a>
      </div>

      <div className="flex flex-1 flex-col px-6 py-5 sm:px-8">
        <div className="flex items-center justify-between">
          <a href="/" className="text-xl font-bold tracking-tight lg:invisible">SupportBot</a>
          <a href="/" className="py-2 text-sm text-neutral-600 hover:text-black">Back to website</a>
        </div>
        {children}
      </div>
    </div>
  );
}

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function LoginField({ label, error, hint, children }: { label: string; error?: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-sm font-medium">{label}</span>
      {children}
      {error ? <span className="mt-1 block text-sm text-red-700">{error}</span>
        : hint ? <span className="mt-1 block text-sm text-neutral-500">{hint}</span> : null}
    </label>
  );
}

export function LoginInput({ className = "", ...p }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...p}
      className={"h-12 w-full rounded-md border border-neutral-400 bg-white px-3.5 text-base outline-none focus:border-[#0b3327] focus:ring-2 focus:ring-[#f7b32b]/40 " + className}
    />
  );
}
