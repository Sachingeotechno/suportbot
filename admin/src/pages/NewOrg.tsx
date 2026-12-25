import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAddMember, useCreateOrg } from "../api/hooks";
import type { Org, Role } from "../api/types";
import { Choice, ExitLink, JInput, JourneyShell, PrimaryBtn, StepFoot, StepHead } from "../components/Journey";
import { useAuth } from "../lib/auth";
import { ROLE_INFO, roleLabel } from "../routes/modules";
import { LoginField } from "./Login";

// A new organization and its people in one flow (decision 89): name it → add people → what next.
// Used by everyone who may create an organization: super admins, and users while sign-up is open.
const STEPS = ["Organization", "People", "Ready"] as const;
type Step = (typeof STEPS)[number];

const slugify = (s: string) => s.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60);
const errText = (e: unknown) => (e ? (e instanceof ApiError ? e.message : String(e)) : null);

interface Added { email: string; name: string | null; role: Role; tempPassword: string | null }

export default function NewOrg() {
  const { me, setOrgId } = useAuth();
  const nav = useNavigate();
  const isSuper = !!me?.user.is_super_admin;
  const back = isSuper ? "/platform/orgs" : "/orgs";

  const create = useCreateOrg();
  const [step, setStep] = useState<Step>("Organization");
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const [org, setOrg] = useState<Org | null>(null);
  const [people, setPeople] = useState<Added[]>([]);

  async function submitOrg(e: FormEvent) {
    e.preventDefault();
    const o = await create.mutateAsync({ name: name.trim(), slug: slug || slugify(name) });
    setOrg(o);
    setStep("People");
  }

  function open(to: string) {
    if (org) setOrgId(org.id);
    nav(to);
  }

  const err = create.error instanceof ApiError ? create.error : null;
  return (
    <JourneyShell<Step>
      steps={STEPS}
      current={step}
      done={{ Organization: !!org, People: step === "Ready" }}
      onJump={org ? (s) => s !== "Organization" && setStep(s) : undefined}
      exit={<ExitLink to={back}>{org ? "Done" : "Cancel"}</ExitLink>}
    >
      {step === "Organization" && (
        <form onSubmit={submitOrg}>
          <StepHead<Step> steps={STEPS} step="Organization" title="Create an organization"
            text={isSuper ? "One organization per company, hospital or school. Its bots, data and people are kept apart from every other organization."
              : "For another branch or client. You become its admin and can switch between organizations at the top."} />
          {create.error && !err?.fields.name && !err?.fields.slug ? (
            <div role="alert" className="mb-4 border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{errText(create.error)}</div>
          ) : null}
          <div className="mb-5">
            <LoginField label="Organization name" error={err?.fields.name}>
              <JInput autoFocus required minLength={2} value={name} placeholder="City Care Hospital"
                onChange={(e) => { setName(e.target.value); if (!slugEdited) setSlug(slugify(e.target.value)); }} />
            </LoginField>
          </div>
          <div className="mb-6">
            <LoginField label="Short name" hint="Lowercase letters, numbers and dashes, used in links. Filled in from the name." error={err?.fields.slug}>
              <JInput required value={slug} placeholder="city-care" pattern="[a-z0-9][a-z0-9-]*"
                onChange={(e) => { setSlug(e.target.value); setSlugEdited(true); }} />
            </LoginField>
          </div>
          <PrimaryBtn type="submit" disabled={create.isPending}>{create.isPending ? "Creating…" : "Create and continue"}</PrimaryBtn>
        </form>
      )}

      {step === "People" && org && (
        <People org={org} isSuper={isSuper} people={people} onAdded={(p) => setPeople((l) => [...l, p])} onNext={() => setStep("Ready")} />
      )}

      {step === "Ready" && org && (
        <>
          <StepHead<Step> steps={STEPS} step="Ready" title={`${org.name} is ready`} text="Here is what was set up, and what usually comes next." />
          <div className="mb-6 rounded-lg border border-neutral-200">
            <div className="border-b border-neutral-200 px-4 py-3">
              <div className="text-sm text-neutral-500">Organization</div>
              <div className="font-medium">{org.name} <span className="font-normal text-neutral-500">· {org.slug}</span></div>
            </div>
            <div className="px-4 py-3">
              <div className="text-sm text-neutral-500">People</div>
              {people.length || !isSuper ? (
                <ul className="mt-1 space-y-1 text-sm">
                  {!isSuper && <li>{me?.user.email} <span className="text-neutral-500">· {roleLabel("org_admin")} (you)</span></li>}
                  {people.map((p) => <li key={p.email}>{p.name ? `${p.name} · ` : ""}{p.email} <span className="text-neutral-500">· {roleLabel(p.role)}</span></li>)}
                </ul>
              ) : (
                <p className="mt-1 text-sm text-amber-800">No one yet. Add at least one organization admin so the organization can be run.</p>
              )}
            </div>
          </div>
          <div className="space-y-3">
            <PrimaryBtn onClick={() => open("/bots/new")}>Create its first bot</PrimaryBtn>
            <button type="button" onClick={() => setStep("People")}
              className="h-12 w-full rounded-md border border-neutral-300 font-medium hover:border-neutral-500">Add more people</button>
          </div>
          <StepFoot onSkip={() => open(isSuper ? "/platform/orgs" : "/overview")} skipLabel={isSuper ? "Back to all organizations" : "Go to the dashboard"} />
        </>
      )}
    </JourneyShell>
  );
}

function People({ org, isSuper, people, onAdded, onNext }: {
  org: Org; isSuper: boolean; people: Added[]; onAdded: (p: Added) => void; onNext: () => void;
}) {
  const add = useAddMember(org.id);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const needAdmin = isSuper && !people.some((p) => p.role === "org_admin");
  const [role, setRole] = useState<Role>(isSuper ? "org_admin" : "editor");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const m = await add.mutateAsync({ email: email.trim(), full_name: fullName.trim() || undefined, role });
    onAdded({ email: m.email, name: m.full_name, role: m.role, tempPassword: m.temp_password ?? null });
    setEmail("");
    setFullName("");
    setRole("editor");
  }

  const err = add.error instanceof ApiError ? add.error : null;
  return (
    <form onSubmit={submit}>
      <StepHead<Step> steps={STEPS} step="People" title="Add people"
        text={needAdmin ? <>Start with the person who runs <b>{org.name}</b>: they get the <b>Organization admin</b> role and can add everyone else.</>
          : "Invite the people who will build bots or answer chats. You can add more later under Team & roles."} />

      {people.length > 0 && (
        <ul className="mb-6 space-y-2">
          {people.map((p) => (
            <li key={p.email} className="rounded-lg border border-neutral-200 px-4 py-3 text-sm">
              <div className="flex items-center justify-between gap-3">
                <span className="min-w-0 truncate"><span className="font-medium">{p.name || p.email}</span>{p.name && <span className="text-neutral-500"> · {p.email}</span>}</span>
                <span className="shrink-0 rounded bg-neutral-100 px-2 py-0.5 text-xs">{roleLabel(p.role)}</span>
              </div>
              {p.tempPassword ? (
                <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-amber-900">
                  Temporary password: <code className="font-mono font-semibold">{p.tempPassword}</code>
                  <span className="block text-xs">Shown only now. Share it privately; they can change it under My account after signing in.</span>
                </div>
              ) : (
                <div className="mt-1 text-xs text-neutral-500">Already has an account: they sign in with their own password.</div>
              )}
            </li>
          ))}
        </ul>
      )}

      {add.error && !err?.fields.email ? (
        <div role="alert" className="mb-4 border-l-2 border-red-600 bg-red-50 px-3.5 py-2.5 text-sm text-red-800">{errText(add.error)}</div>
      ) : null}
      <div className="mb-4 grid gap-4 sm:grid-cols-2">
        <LoginField label="Email" error={err?.fields.email}>
          <JInput type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@company.com" />
        </LoginField>
        <LoginField label="Full name (optional)">
          <JInput value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="Priya Sharma" />
        </LoginField>
      </div>
      <div className="mb-5">
        <span className="mb-1.5 block text-sm font-medium">Role</span>
        <div className="grid gap-2 sm:grid-cols-2">
          {(["org_admin", "editor", "operator", "viewer"] as Role[]).map((r) => (
            <Choice key={r} selected={role === r} onClick={() => setRole(r)} title={roleLabel(r)} text={ROLE_INFO[r].summary.split(":")[0]} />
          ))}
        </div>
      </div>
      <button type="submit" disabled={add.isPending}
        className="mb-3 h-12 w-full rounded-md border border-[#0b3327] font-medium text-[#0b3327] hover:bg-[#e6f2ec] disabled:opacity-60">
        {add.isPending ? "Adding…" : people.length ? "Add another person" : "Add person"}
      </button>
      <PrimaryBtn type="button" onClick={onNext}>{people.length ? "Continue" : "Continue without adding anyone"}</PrimaryBtn>
      {needAdmin && people.length > 0 && <p className="mt-2 text-sm text-amber-800">No organization admin yet: add one so someone can run it.</p>}
    </form>
  );
}
