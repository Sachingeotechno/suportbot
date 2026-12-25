import { useState, type FormEvent } from "react";
import { useChangePassword, useTotpDisable, useTotpEnable, useTotpSetup, useUpdateMe } from "../api/hooks";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader } from "../components/ui";
import { useAuth } from "../lib/auth";

const digits = (s: string) => s.replace(/\D/g, "").slice(0, 6);

function TwoFactor() {
  const { me } = useAuth();
  const setup = useTotpSetup();
  const enable = useTotpEnable();
  const disable = useTotpDisable();
  const [code, setCode] = useState("");
  const [pw, setPw] = useState("");
  const on = !!me?.user.totp_enabled;
  const pending = setup.data && !on;

  return (
    <Card title="Two-factor login" actions={<Badge>{on ? "on" : "off"}</Badge>}>
      {on ? (
        <form className="grid max-w-md gap-3" onSubmit={(e) => { e.preventDefault(); disable.mutate({ password: pw, code }, { onSuccess: () => { setPw(""); setCode(""); } }); }}>
          <p className="text-sm text-slate-600">Signing in asks for a code from your authenticator app. To turn it off, confirm with your password and a current code.</p>
          <Field label="Password" error={fieldErr(disable.error, "password")}><Input type="password" value={pw} onChange={(e) => setPw(e.target.value)} required /></Field>
          <Field label="Code" error={fieldErr(disable.error, "code")}><Input inputMode="numeric" value={code} onChange={(e) => setCode(digits(e.target.value))} required /></Field>
          <div><Button variant="danger" type="submit" disabled={disable.isPending}>Turn off two-factor login</Button></div>
        </form>
      ) : pending ? (
        <form className="grid max-w-lg gap-3" onSubmit={(e) => { e.preventDefault(); enable.mutate(code, { onSuccess: () => { setCode(""); setup.reset(); } }); }}>
          <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-700">
            <li>Open an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…).</li>
            <li>Add an account with this key (time-based), or on your phone tap the link below.</li>
            <li>Type the 6-digit code it shows.</li>
          </ol>
          <div className="rounded-md bg-slate-50 p-3">
            <div className="text-xs text-slate-500">Setup key (shown once)</div>
            <code className="block select-all break-all font-mono text-base tracking-wider">{setup.data.secret.match(/.{1,4}/g)?.join(" ")}</code>
            <a className="mt-1 inline-block text-xs text-indigo-700 underline" href={setup.data.otpauth_uri}>Open in authenticator app</a>
          </div>
          <Field label="Code from the app" error={fieldErr(enable.error, "code")}>
            <Input inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(digits(e.target.value))} autoFocus required />
          </Field>
          <div className="flex gap-2"><Button type="submit" disabled={enable.isPending || code.length !== 6}>Turn on</Button>
            <Button variant="ghost" type="button" onClick={() => setup.reset()}>Cancel</Button></div>
          <ErrorBox error={!fieldErr(enable.error, "code") && enable.error} />
        </form>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-slate-600">Protect your account with a 6-digit code from a phone app in addition to your password. Recommended for org admins.</p>
          <Button onClick={() => setup.mutate()} disabled={setup.isPending}>Set up two-factor login</Button>
          {enable.isSuccess && <p className="text-sm text-green-700">Two-factor login is on.</p>}
          <ErrorBox error={setup.error} />
        </div>
      )}
      <ErrorBox error={!fieldErr(disable.error, "password") && !fieldErr(disable.error, "code") && disable.error} />
      <p className="mt-3 text-xs text-slate-500">Lost your phone? Your organization admin can reset two-factor login for you under Team & roles.</p>
    </Card>
  );
}

function Details() {
  const { me } = useAuth();
  const update = useUpdateMe();
  const [name, setName] = useState(me?.user.full_name ?? "");
  const [email, setEmail] = useState(me?.user.email ?? "");
  const [pw, setPw] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const emailChanged = email.trim().toLowerCase() !== (me?.user.email ?? "");
  const nameChanged = name.trim() !== (me?.user.full_name ?? "");

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaved(null);
    const msg = emailChanged ? "Saved. Sign in with your new email from now on." : "Saved.";
    await update.mutateAsync({
      ...(nameChanged ? { full_name: name.trim() } : {}),
      ...(emailChanged ? { email: email.trim(), current_password: pw } : {}),
    });
    setPw("");
    setSaved(msg);
  }
  return (
    <Card title="Your details">
      <form onSubmit={submit} className="grid max-w-md gap-3">
        <Field label="Full name" error={fieldErr(update.error, "full_name")}>
          <Input value={name} onChange={(e) => { setName(e.target.value); setSaved(null); }} required minLength={1} maxLength={100} />
        </Field>
        <Field label="Email (you sign in with this)" error={fieldErr(update.error, "email")}>
          <Input type="email" value={email} onChange={(e) => { setEmail(e.target.value); setSaved(null); }} required />
        </Field>
        {emailChanged && (
          <Field label="Current password" hint="Needed to change your email." error={fieldErr(update.error, "current_password")}>
            <Input type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} required />
          </Field>
        )}
        <div><Button type="submit" disabled={update.isPending || (!nameChanged && !emailChanged)}>Save details</Button></div>
        <ErrorBox error={!fieldErr(update.error, "email") && !fieldErr(update.error, "current_password") && !fieldErr(update.error, "full_name") && update.error} />
        {saved && <p className="text-sm text-green-700">{saved}</p>}
      </form>
    </Card>
  );
}

function Password() {
  const change = useChangePassword();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  async function submit(e: FormEvent) {
    e.preventDefault();
    await change.mutateAsync({ current_password: cur, new_password: next });
    setCur(""); setNext("");
  }
  return (
    <Card title="Password">
      <form onSubmit={submit} className="grid max-w-md gap-3">
        <Field label="Current password"><Input type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} required /></Field>
        <Field label="New password (8+ characters)" error={fieldErr(change.error, "new_password")}>
          <Input type="password" autoComplete="new-password" minLength={8} value={next} onChange={(e) => setNext(e.target.value)} required />
        </Field>
        <div><Button type="submit" disabled={change.isPending}>Change password</Button></div>
        <ErrorBox error={!fieldErr(change.error, "new_password") && change.error} />
        {change.isSuccess && <p className="text-sm text-green-700">Password changed.</p>}
      </form>
    </Card>
  );
}

export default function Account() {
  const { me } = useAuth();
  return (
    <div className="space-y-4">
      <PageHeader title="My account" subtitle={me?.user.email} />
      <Details />
      <Password />
      <TwoFactor />
    </div>
  );
}
