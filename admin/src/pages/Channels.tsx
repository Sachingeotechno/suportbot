import { useEffect, useState, type FormEvent } from "react";
import { useOutboundCall, usePhone, useRemovePhone, useSavePhone, useApiKeys, useCreateKey, useRemoveWhatsApp, useRevokeKey, useSaveWhatsApp, useSecrets, useUpdateKey, useUpdateWidget, useWhatsApp, useWidget } from "../api/hooks";
import type { ApiKey, PhoneProvider, TransferType, WidgetSettings } from "../api/types";
import BotPicker from "../components/BotPicker";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, Notice, PageHeader, Select, Table } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";

const parseOrigins = (s: string) => s.split(/[\s,]+/).map((o) => o.trim()).filter(Boolean);

export function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button variant="secondary" type="button" onClick={async () => { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1500); }}>
      {done ? "Copied" : "Copy"}
    </Button>
  );
}

function WidgetCard({ botId }: { botId: string }) {
  const { can } = useAuth();
  const widget = useWidget(botId);
  const save = useUpdateWidget(botId);
  const [w, setW] = useState<WidgetSettings | null>(null);
  useEffect(() => { if (widget.data) setW(widget.data); }, [widget.data]);
  if (!w) return null;
  const set = (p: Partial<WidgetSettings>) => setW({ ...w, ...p });
  return (
    <Card title="Widget look" actions={can("editor") && <Button onClick={() => save.mutate(w)} disabled={save.isPending}>Save</Button>}>
      <div className="grid gap-4 lg:grid-cols-[1fr_260px]">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Title (default: bot name)"><Input value={w.title ?? ""} onChange={(e) => set({ title: e.target.value || null })} /></Field>
          <Field label="Subtitle"><Input value={w.subtitle ?? ""} placeholder="Usually replies instantly" onChange={(e) => set({ subtitle: e.target.value || null })} /></Field>
          <Field label="Colour" error={fieldErr(save.error, "primary_color")}>
            <div className="flex gap-2"><input type="color" value={w.primary_color} onChange={(e) => set({ primary_color: e.target.value })} className="h-8 w-12 rounded border" />
              <Input value={w.primary_color} onChange={(e) => set({ primary_color: e.target.value })} /></div>
          </Field>
          <Field label="Position">
            <Select value={w.position} onChange={(e) => set({ position: e.target.value as WidgetSettings["position"] })}>
              <option value="right">Bottom right</option><option value="left">Bottom left</option>
            </Select>
          </Field>
          <Field label="Launcher text"><Input value={w.launcher_text} maxLength={30} onChange={(e) => set({ launcher_text: e.target.value })} /></Field>
          <div className="space-y-2 pt-6 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" checked={w.show_launcher_text} onChange={(e) => set({ show_launcher_text: e.target.checked })} /> Show launcher text</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={w.open_on_load} onChange={(e) => set({ open_on_load: e.target.checked })} /> Open on page load</label>
          </div>
        </div>
        <div className="relative h-56 rounded-lg border border-dashed border-slate-300 bg-slate-50">
          <span className="absolute left-3 top-2 text-xs text-slate-400">Preview</span>
          <div className={`absolute bottom-3 ${w.position === "right" ? "right-3" : "left-3"} flex items-center gap-2 rounded-full px-4 py-2 text-sm font-semibold text-white shadow-lg`} style={{ background: w.primary_color }}>
            💬 {w.show_launcher_text && w.launcher_text}
          </div>
        </div>
      </div>
      <ErrorBox error={save.error} />
      {save.isSuccess && <p className="mt-2 text-xs text-green-700">Saved. Widgets pick it up on the next page load (no publish needed).</p>}
    </Card>
  );
}

function KeyRow({ k }: { k: ApiKey }) {
  const { can } = useAuth();
  const update = useUpdateKey();
  const revoke = useRevokeKey();
  const [edit, setEdit] = useState(false);
  const [origins, setOrigins] = useState((k.allowed_origins ?? []).join("\n"));
  return (
    <tr className={k.revoked_at ? "opacity-50" : ""}>
      <td className="px-3 py-2 font-mono text-xs">{k.prefix}…</td>
      <td className="px-3 py-2"><Badge>{k.kind === "public_widget" ? "widget" : "server"}</Badge></td>
      <td className="px-3 py-2 text-xs">
        {edit ? (
          <div className="space-y-1">
            <textarea className="w-full rounded border border-slate-300 p-1 font-mono text-xs" rows={3} value={origins} onChange={(e) => setOrigins(e.target.value)} />
            <div className="flex gap-1">
              <Button onClick={() => update.mutate({ id: k.id, allowed_origins: parseOrigins(origins) }, { onSuccess: () => setEdit(false) })}>Save</Button>
              <Button variant="ghost" onClick={() => setEdit(false)}>Cancel</Button>
            </div>
            <ErrorBox error={update.error} />
          </div>
        ) : k.kind === "server" ? "any (server-to-server)" : (k.allowed_origins?.length ? k.allowed_origins.join(", ") : <span className="text-amber-700">only the full-page chat</span>)}
      </td>
      <td className="px-3 py-2 text-xs text-slate-500">{k.revoked_at ? "revoked" : new Date(k.created_at).toLocaleDateString()}</td>
      <td className="whitespace-nowrap px-3 py-2 text-right">
        {can("editor") && !k.revoked_at && (<>
          {k.kind === "public_widget" && !edit && <Button variant="ghost" onClick={() => setEdit(true)}>Edit sites</Button>}
          <Button variant="ghost" onClick={() => confirm("Revoke this key? Widgets using it stop working.") && revoke.mutate(k.id)}>Revoke</Button>
        </>)}
      </td>
    </tr>
  );
}

export function WhatsAppCard({ botId }: { botId: string }) {
  const { orgId, can } = useAuth();
  const wa = useWhatsApp(botId);
  const save = useSaveWhatsApp(botId);
  const remove = useRemoveWhatsApp(botId);
  const secrets = useSecrets(orgId).data ?? [];
  const [form, setForm] = useState<{ phone_number_id: string; access_token_secret: string; app_secret_secret: string; enabled: boolean } | null>(null);
  useEffect(() => {
    if (wa.data) setForm({ phone_number_id: wa.data.phone_number_id ?? "", access_token_secret: wa.data.access_token_secret ?? "",
                           app_secret_secret: wa.data.app_secret_secret ?? "", enabled: wa.data.configured ? wa.data.enabled : true });
  }, [wa.data]);
  if (!form || !wa.data) return <ErrorBox error={wa.error} />;
  const admin = can("org_admin");
  const set = (p: Partial<typeof form>) => setForm({ ...form, ...p });
  const webhook = `${window.location.origin}${wa.data.webhook_path}`;
  const opts = (kind: string) => secrets.filter((s) => s.kind === kind);
  return (
    <Card title="WhatsApp (Cloud API)" actions={wa.data.configured ? <Badge>{wa.data.enabled ? "connected" : "disabled"}</Badge> : <Badge>not set up</Badge>}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Phone number ID (from Meta)" error={fieldErr(save.error, "phone_number_id")}>
          <Input value={form.phone_number_id} disabled={!admin} onChange={(e) => set({ phone_number_id: e.target.value.trim() })} />
        </Field>
        <Field label="Access token secret (api_token)" error={fieldErr(save.error, "access_token_secret")}>
          <Select value={form.access_token_secret} disabled={!admin} onChange={(e) => set({ access_token_secret: e.target.value })}>
            <option value="">Choose…</option>{opts("api_token").map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
          </Select>
        </Field>
        <Field label="App secret (webhook_secret)" error={fieldErr(save.error, "app_secret_secret")}>
          <Select value={form.app_secret_secret} disabled={!admin} onChange={(e) => set({ app_secret_secret: e.target.value })}>
            <option value="">Choose…</option>{opts("webhook_secret").map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
          </Select>
        </Field>
      </div>
      {admin && (
        <div className="mt-3 flex items-center gap-3">
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Enabled</label>
          <Button onClick={() => save.mutate(form)} disabled={save.isPending || !form.phone_number_id || !form.access_token_secret || !form.app_secret_secret}>Save</Button>
          {wa.data.configured && <Button variant="danger" onClick={() => confirm("Disconnect WhatsApp from this bot?") && remove.mutate()}>Disconnect</Button>}
        </div>
      )}
      <ErrorBox error={!fieldErr(save.error, "phone_number_id") && save.error} />
      {wa.data.configured && (
        <div className="mt-4 space-y-2 rounded-md bg-slate-50 p-3 text-sm">
          <p className="text-slate-600">In the Meta app dashboard → WhatsApp → Configuration, set:</p>
          <div className="flex items-center gap-2"><span className="w-28 text-xs text-slate-500">Callback URL</span><code className="flex-1 break-all text-xs">{webhook}</code><Copy text={webhook} /></div>
          <div className="flex items-center gap-2"><span className="w-28 text-xs text-slate-500">Verify token</span><code className="flex-1 break-all text-xs">{wa.data.verify_token}</code><Copy text={wa.data.verify_token ?? ""} /></div>
          <p className="text-xs text-slate-500">Subscribe to the <b>messages</b> field. The server must be reachable over HTTPS from the internet.</p>
        </div>
      )}
      {!admin && <p className="mt-2 text-xs text-slate-500">Only an org admin can change the WhatsApp connection.</p>}
    </Card>
  );
}

const PROVIDERS: Record<PhoneProvider, { name: string; tokenHint: string; numberHint: string }> = {
  twilio: { name: "Twilio", tokenHint: "The Twilio Auth Token, saved on the Secrets page as kind api_token",
            numberHint: "With country code, e.g. +14155550123" },
  plivo: { name: "Plivo", tokenHint: "The Plivo Auth Token, saved on the Secrets page as kind api_token",
           numberHint: "With country code, e.g. +918031234567" },
  smartping: { name: "Smartping", tokenHint: "Optional: the Smartping x-api-token (kind api_token), needed only for outbound calls",
               numberHint: "Your Smartping DID with country code, e.g. +912269084581" },
};

export function PhoneCard({ botId }: { botId: string }) {
  const { orgId, can } = useAuth();
  const ph = usePhone(botId);
  const save = useSavePhone(botId);
  const remove = useRemovePhone(botId);
  const secrets = useSecrets(orgId).data ?? [];
  type F = { provider: PhoneProvider; account_sid: string; auth_id: string; auth_token_secret: string; phone_number: string; sms_after_booking: boolean;
             public_url: string; api_base_url: string; transfer_type: TransferType; transfer_queue_id: string; transfer_number: string; enabled: boolean };
  const [form, setForm] = useState<F | null>(null);
  useEffect(() => {
    if (ph.data) setForm({ provider: ph.data.provider ?? "twilio", account_sid: ph.data.account_sid ?? "", auth_id: ph.data.auth_id ?? "",
                           auth_token_secret: ph.data.auth_token_secret ?? "", phone_number: ph.data.phone_number ?? "",
                           sms_after_booking: ph.data.sms_after_booking, public_url: ph.data.public_url ?? "",
                           api_base_url: ph.data.api_base_url ?? "", transfer_type: ph.data.transfer_type ?? "none",
                           transfer_queue_id: ph.data.transfer_queue_id ?? "", transfer_number: ph.data.transfer_number ?? "",
                           enabled: ph.data.configured ? ph.data.enabled : true });
  }, [ph.data]);
  if (!form || !ph.data) return <ErrorBox error={ph.error} />;
  const admin = can("org_admin");
  const set = (p: Partial<F>) => setForm({ ...form, ...p });
  const P = PROVIDERS[form.provider];
  const twilio = form.provider === "twilio", plivo = form.provider === "plivo", sping = form.provider === "smartping";
  const tokenSecrets = secrets.filter((x) => x.kind === "api_token");
  const n = form.phone_number;
  const numErr = !n ? undefined : !n.startsWith("+") ? `Add the country code with +, e.g. +91${n.replace(/^0+/, "")} for an Indian number`
    : !/^\+[1-9]\d{7,14}$/.test(n) ? "Digits only after the +, e.g. +14155550123" : undefined;
  const sid = form.account_sid;
  const sidErr = !twilio || !sid ? undefined : sid.startsWith("PN") ? "This is the phone number's SID (PN…). Use the Account SID (AC…) from the Twilio Console home page."
    : !/^AC[0-9a-fA-F]{32}$/.test(sid) ? "The Account SID starts with AC and has 34 characters" : undefined;
  const aid = form.auth_id;
  const aidErr = !plivo || !aid ? undefined : !/^[A-Za-z0-9]{10,40}$/.test(aid) ? "Letters and digits only, as shown on the Plivo Console overview (often starts with MA)" : undefined;
  const apiErr = !sping || !form.api_base_url ? undefined : !/^https:\/\/\S+$/.test(form.api_base_url) ? "Starts with https://, e.g. the host Smartping gave you" : undefined;
  const qErr = sping && form.transfer_type === "queue" && !form.transfer_queue_id ? "The InTalk queue id Smartping gave you" : undefined;
  const tnErr = sping && form.transfer_type === "external_number" && !/^\+?\d{6,15}$/.test(form.transfer_number) ? "A phone number, e.g. +919812345678" : undefined;
  const accountOk = twilio ? !!sid && !sidErr : plivo ? !!aid && !aidErr : true;
  const tokenOk = sping ? (!form.api_base_url || !!form.auth_token_secret) : !!form.auth_token_secret;
  const noSecret = tokenSecrets.length || sping ? undefined : `No api_token secret yet: open Settings → Secrets, add the ${P.name} Auth Token (kind api_token), then come back`;
  const local = /^(localhost|127\.|\[::1\])/.test(window.location.hostname);
  const pub = (form.public_url.trim() || ph.data.public_url || (local ? "" : window.location.origin)).replace(/\/$/, "");
  const webhook = pub ? `${pub}/api/v1/webhooks/${form.provider}/voice` : "";
  const streamUrl = pub && ph.data.stream_key ? `${pub.replace(/^https:/, "wss:")}/api/v1/smartping/stream/${ph.data.stream_key}` : "";
  const streamTemplate = streamUrl ? `${streamUrl}?bot_phone_number={{did_number}}&origination_number={{origination_number}}&call_direction={{call_direction}}&call_uuid={{call_uuid}}` : "";
  const pu = form.public_url.trim();
  const urlErr = !pu ? undefined : !/^https:\/\/[^/\s]+\/?$/.test(pu) ? "Only the address, starting with https://, e.g. https://abc123.ngrok-free.app" : undefined;
  const savedOther = ph.data.configured && ph.data.provider !== form.provider;
  const submit = (rotate = false) => save.mutate({
    ...form, account_sid: twilio ? form.account_sid : null, auth_id: plivo ? form.auth_id : null,
    auth_token_secret: form.auth_token_secret || null, public_url: form.public_url.trim() || null,
    api_base_url: sping ? form.api_base_url.trim() || null : null, transfer_queue_id: sping && form.transfer_queue_id ? form.transfer_queue_id : null,
    transfer_number: sping && form.transfer_number ? form.transfer_number : null, transfer_type: sping ? form.transfer_type : "none", rotate_stream_key: rotate });
  const errFields = ["phone_number", "account_sid", "auth_id", "auth_token_secret", "api_base_url", "transfer_queue_id", "transfer_number"];
  return (
    <Card title={`Phone calls (${P.name})`} actions={ph.data.configured ? <Badge>{ph.data.enabled ? `connected · ${PROVIDERS[ph.data.provider ?? "twilio"].name}` : "disabled"}</Badge> : <Badge>not set up</Badge>}>
      <p className="mb-3 text-sm text-slate-600">
        People call your {P.name} number and talk to the bot (Gemini Live voice). It answers from the published bot, books with the
        same forms, and confirms when the caller says "yes"{sping ? "" : " or presses 1"}. The caller's own number is offered as their mobile number.
        {sping && " With Smartping the bot can also hand the call to your team and call customers itself."}
      </p>
      <div className="mb-3 flex items-center gap-4 text-sm">
        <span className="text-slate-500">Phone provider</span>
        {(Object.keys(PROVIDERS) as PhoneProvider[]).map((k) => (
          <label key={k} className="flex items-center gap-1.5">
            <input type="radio" name={`provider-${botId}`} checked={form.provider === k} disabled={!admin} onChange={() => set({ provider: k })} /> {PROVIDERS[k].name}
          </label>
        ))}
      </div>
      {savedOther && <Notice>Saving switches this bot from {PROVIDERS[ph.data.provider].name} to {P.name}. Calls to the old number stop being answered.</Notice>}
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label={`${P.name} phone number`} hint={P.numberHint} error={fieldErr(save.error, "phone_number") || numErr}>
          <Input value={form.phone_number} disabled={!admin} placeholder="+…" onChange={(e) => set({ phone_number: e.target.value.replace(/[\s()-]/g, "") })} />
        </Field>
        {twilio && (
          <Field label="Account SID" hint="Twilio Console home page → Account Info (starts with AC)" error={fieldErr(save.error, "account_sid") || sidErr}>
            <Input value={form.account_sid} disabled={!admin} placeholder="AC…" onChange={(e) => set({ account_sid: e.target.value.trim() })} />
          </Field>
        )}
        {plivo && (
          <Field label="Auth ID" hint="Plivo Console → Overview → Account (Auth ID)" error={fieldErr(save.error, "auth_id") || aidErr}>
            <Input value={form.auth_id} disabled={!admin} placeholder="MA…" onChange={(e) => set({ auth_id: e.target.value.trim() })} />
          </Field>
        )}
        {sping && (
          <Field label="API host (outbound calls)" hint="Optional. The https host Smartping gave you for the call-customer API" error={fieldErr(save.error, "api_base_url") || apiErr}>
            <Input value={form.api_base_url} disabled={!admin} placeholder="https://…" onChange={(e) => set({ api_base_url: e.target.value.trim() })} />
          </Field>
        )}
        <Field label={sping ? "API token secret" : "Auth token secret"} hint={P.tokenHint} error={fieldErr(save.error, "auth_token_secret") || noSecret}>
          <Select value={form.auth_token_secret} disabled={!admin} onChange={(e) => set({ auth_token_secret: e.target.value })}>
            <option value="">{sping ? "None (inbound only)" : "Choose…"}</option>{tokenSecrets.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
          </Select>
        </Field>
      </div>
      {sping && (
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <Field label="When the bot hands over to a person" hint="Sent to Smartping as a transfer">
            <Select value={form.transfer_type} disabled={!admin} onChange={(e) => set({ transfer_type: e.target.value as TransferType })}>
              <option value="none">End the call (no transfer)</option>
              <option value="queue">Transfer to an InTalk queue</option>
              <option value="external_number">Transfer to a phone number</option>
            </Select>
          </Field>
          {form.transfer_type === "queue" && (
            <Field label="Queue id" error={fieldErr(save.error, "transfer_queue_id") || qErr}>
              <Input value={form.transfer_queue_id} disabled={!admin} placeholder="daf72882-…" onChange={(e) => set({ transfer_queue_id: e.target.value.trim() })} />
            </Field>
          )}
          {form.transfer_type === "external_number" && (
            <Field label="Transfer to number" error={fieldErr(save.error, "transfer_number") || tnErr}>
              <Input value={form.transfer_number} disabled={!admin} placeholder="+91…" onChange={(e) => set({ transfer_number: e.target.value.replace(/[\s()-]/g, "") })} />
            </Field>
          )}
        </div>
      )}
      <div className="mt-3">
        <Field label="Public address of this server (https)" hint={local ? `${P.name} cannot reach localhost. Paste the https address of your tunnel (e.g. from ngrok) or domain, then Save.` : "Leave empty to use this page's address."} error={fieldErr(save.error, "public_url") || urlErr}>
          <Input value={form.public_url} disabled={!admin} placeholder="https://abc123.ngrok-free.app" onChange={(e) => set({ public_url: e.target.value.trim() })} />
        </Field>
      </div>
      {admin && (
        <div className="mt-3 flex flex-wrap items-center gap-4">
          {!sping && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.sms_after_booking} onChange={(e) => set({ sms_after_booking: e.target.checked })} /> Text the reference number to the caller after a booking</label>}
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Enabled</label>
          <Button onClick={() => submit()} disabled={save.isPending || !form.phone_number || !accountOk || !tokenOk || !!numErr || !!urlErr || !!apiErr || !!qErr || !!tnErr}>Save</Button>
          {ph.data.configured && <Button variant="danger" onClick={() => confirm("Disconnect the phone number from this bot?") && remove.mutate()}>Disconnect</Button>}
          {save.isSuccess && <span className="text-sm text-emerald-700">Saved</span>}
        </div>
      )}
      <ErrorBox error={!errFields.some((f) => fieldErr(save.error, f)) && save.error} />
      {ph.data.configured && !savedOther && (
        <div className="mt-4 space-y-2 rounded-md bg-slate-50 p-3 text-sm">
          {twilio && <p className="text-slate-600">In Twilio Console → Phone Numbers → your number → <b>Voice configuration</b>, set <b>A call comes in</b> to:</p>}
          {plivo && <p className="text-slate-600">In Plivo Console → Voice → <b>Applications</b>, create an XML application with this <b>Answer URL</b> (method POST). Then open Phone Numbers → your number, set <b>Application Type</b> to XML Application and pick it:</p>}
          {sping && <p className="text-slate-600">Send Smartping this <b>WebSocket URL</b> for your DID. They add the call details after the <code>?</code>. The long part after <code>/stream/</code> is this channel's key: share it only with Smartping.</p>}
          {!sping && (webhook
            ? <div className="flex items-center gap-2"><span className="w-28 text-xs text-slate-500">{twilio ? "Webhook (POST)" : "Answer URL (POST)"}</span><code className="flex-1 break-all text-xs">{webhook}</code><Copy text={webhook} /></div>
            : <p className="text-xs text-amber-700">Fill in <b>Public address of this server</b> above and Save: the full address appears here, ready to copy.</p>)}
          {sping && (streamTemplate
            ? <div className="flex items-center gap-2"><span className="w-28 text-xs text-slate-500">WebSocket URL</span><code className="flex-1 break-all text-xs">{streamTemplate}</code><Copy text={streamTemplate} /></div>
            : <p className="text-xs text-amber-700">Fill in <b>Public address of this server</b> above and Save: the WebSocket URL appears here, ready to copy.</p>)}
          {sping && admin && <button className="text-xs text-slate-500 underline" onClick={() => confirm("Make a new key? The old WebSocket URL stops working until Smartping has the new one.") && submit(true)}>Make a new key</button>}
          {plivo && form.sms_after_booking && <p className="text-xs text-slate-500">SMS to Indian numbers through Plivo needs a DLT-registered sender and template; without it the booking still works, only the text is not delivered.</p>}
          <p className="text-xs text-slate-500">The bot must be published. Voice settings (model, voice, longest call) come from Bot builder → Voice calls; the switch there is only for the website microphone.</p>
        </div>
      )}
      {ph.data.configured && ph.data.provider === "smartping" && !savedOther && <OutboundCall botId={botId} ready={!!ph.data.api_base_url && !!ph.data.auth_token_secret} />}
      {!admin && <p className="mt-2 text-xs text-slate-500">Only an org admin can change the phone connection.</p>}
    </Card>
  );
}

function OutboundCall({ botId, ready }: { botId: string; ready: boolean }) {
  const call = useOutboundCall(botId);
  const [f, setF] = useState({ phone_number: "", name: "", purpose: "" });
  const numErr = f.phone_number && !/^\+?\d{10,15}$/.test(f.phone_number) ? "10-digit mobile, or with country code" : undefined;
  return (
    <div className="mt-4 rounded-md border border-slate-200 p-3">
      <p className="mb-2 text-sm font-medium">Call a customer</p>
      {!ready ? <p className="text-xs text-slate-500">Add the API host and API token secret above and Save to let the bot place calls.</p> : (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Mobile number" error={fieldErr(call.error, "phone_number") || numErr}>
              <Input value={f.phone_number} placeholder="98…" onChange={(e) => setF({ ...f, phone_number: e.target.value.replace(/[\s()-]/g, "") })} />
            </Field>
            <Field label="Name (optional)"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
            <Field label="Why the bot is calling (optional)" hint="e.g. to confirm tomorrow's appointment">
              <Input value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} />
            </Field>
          </div>
          <div className="mt-2 flex items-center gap-3">
            <Button onClick={() => confirm(`Ask Smartping to call ${f.phone_number} now?`) && call.mutate({ phone_number: f.phone_number, name: f.name || null, purpose: f.purpose || null })}
                    disabled={call.isPending || !f.phone_number || !!numErr}>Call now</Button>
            {call.isSuccess && <span className="text-sm text-emerald-700">Call requested to {call.data.to}</span>}
          </div>
          <ErrorBox error={!fieldErr(call.error, "phone_number") && call.error} />
        </>
      )}
    </div>
  );
}

export default function Channels() {
  const current = useCurrentBot();
  const { can } = useAuth();
  const botId = current.botId;
  const keys = useApiKeys(can("editor") ? botId : null);
  const create = useCreateKey(botId);
  const [origins, setOrigins] = useState("");
  const [kind, setKind] = useState<ApiKey["kind"]>("public_widget");
  const [fresh, setFresh] = useState<ApiKey | null>(null);
  const base = window.location.origin;
  const bot = current.bot;
  const shownKey = fresh?.key ?? "pk_live_…";
  const embed = `<script src="${base}/widget.js" data-bot="${bot?.slug ?? "your-bot"}" data-key="${shownKey}" async></script>`;
  const pageUrl = `${base}/c/${bot?.slug ?? "your-bot"}?k=${shownKey}`;

  async function submit(e: FormEvent) {
    e.preventDefault();
    const k = await create.mutateAsync({ kind, allowed_origins: kind === "public_widget" ? parseOrigins(origins) : [] });
    setFresh(k);
    setOrigins("");
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Channels" subtitle="Put the bot on your website (widget look, keys, allowed sites, embed code), on WhatsApp and on a phone number." />
        <BotPicker current={current} />
      </div>
      {bot && (
        <>
          {bot.status !== "live" && (
            <Notice>This bot is not live yet. Publish it in the Bot builder, otherwise the widget shows "not available".</Notice>
          )}
          <WidgetCard botId={bot.id} />
          {can("editor") && (
            <Card title="Keys and allowed websites">
              {fresh?.key && (
                <div className="mb-3 rounded-md border border-green-200 bg-green-50 p-3 text-sm">
                  <p className="font-medium text-green-900">New key. It is shown only once; the embed code below already contains it.</p>
                  <div className="mt-2 flex items-center gap-2"><code className="break-all rounded bg-white px-2 py-1 text-xs">{fresh.key}</code><Copy text={fresh.key} /></div>
                </div>
              )}
              <form onSubmit={submit} className="mb-4 grid gap-3 sm:grid-cols-[160px_1fr_auto] sm:items-end">
                <Field label="Kind">
                  <Select value={kind} onChange={(e) => setKind(e.target.value as ApiKey["kind"])}>
                    <option value="public_widget">Website widget</option>
                    {can("org_admin") && <option value="server">Server (secret)</option>}
                  </Select>
                </Field>
                <Field label="Allowed websites (one per line, e.g. https://www.cityhospital.in)" error={fieldErr(create.error, "allowed_origins")}>
                  <textarea className="w-full rounded-md border border-slate-300 px-3 py-1.5 font-mono text-xs" rows={2} disabled={kind === "server"} value={origins} onChange={(e) => setOrigins(e.target.value)} />
                </Field>
                <Button type="submit" disabled={create.isPending}>Create key</Button>
              </form>
              <ErrorBox error={!fieldErr(create.error, "allowed_origins") && create.error} />
              <ErrorBox error={keys.error} />
              <Table head={["Key", "Kind", "Allowed websites", "Created", ""]}>
                {keys.data?.map((k) => <KeyRow key={k.id} k={k} />)}
              </Table>
              {keys.data?.length === 0 && <p className="py-3 text-center text-sm text-slate-500">No keys yet.</p>}
              <p className="mt-3 text-xs text-slate-500">The full-page chat on this server ({base}) is always allowed. Requests from any other site are rejected unless listed.</p>
            </Card>
          )}
          {can("editor") && <WhatsAppCard botId={bot.id} />}
          {can("editor") && <PhoneCard botId={bot.id} />}
          <Card title="Embed code">
            <p className="mb-2 text-sm text-slate-600">Paste before <code>&lt;/body&gt;</code> on every page where the chat should appear.</p>
            <div className="flex items-start gap-2"><pre className="flex-1 overflow-x-auto rounded bg-slate-900 p-3 text-xs text-slate-100">{embed}</pre><Copy text={embed} /></div>
            <p className="mb-2 mt-4 text-sm text-slate-600">Full-page chat (for QR codes in the lobby):</p>
            <div className="flex items-start gap-2"><pre className="flex-1 overflow-x-auto rounded bg-slate-100 p-3 text-xs">{pageUrl}</pre><Copy text={pageUrl} /></div>
            {!fresh && <p className="mt-2 text-xs text-slate-500">Create a key to get the code with the key filled in (keys are shown only once).</p>}
          </Card>
        </>
      )}
    </div>
  );
}
