// SupportBot web widget (design §11). Embed:
//   <script src="https://bot.example.com/widget.js" data-bot="city-care" data-key="pk_live_…" async></script>
// Full page: /c/{slug}?k={key}  (c.html loads this script with data-mode="page")
import { ApiError, ChatApi, type BotConfig, type Button, type ChatMessage, type TokenRecord } from "./api";
import { CALL_ENDED_TEXT, VoiceCall, wsUrl, type VoiceEvent, type VoiceState } from "./voice";
import { T, type Lang } from "./i18n";
import { renderMarkdown } from "./markdown";
import { css } from "./styles";
import { downloadTokenImage } from "./tokenImage";

const CHAT_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
const MIC_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5"/></svg>';

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function visitorId(slug: string): string {
  const k = `sb.visitor.${slug}`;
  let v = localStorage.getItem(k);
  if (!v) {
    const r = crypto.getRandomValues(new Uint8Array(12));
    v = "v_" + Array.from(r, (b) => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem(k, v);
  }
  return v;
}

class Widget {
  private api: ChatApi;
  private cfg!: BotConfig;
  private root: ShadowRoot;
  private panel!: HTMLDivElement;
  private log!: HTMLDivElement;
  private input!: HTMLInputElement;
  private sendBtn!: HTMLButtonElement;
  private launcher?: HTMLButtonElement;
  private lang: Lang | null;
  private started = false;
  private busy = false;
  private lastId = 0;                       // highest message id shown (for the live stream)
  private live: AbortController | null = null;
  private call: VoiceCall | null = null;
  private callBar?: HTMLDivElement;
  private micBtn?: HTMLButtonElement;
  private vUser: HTMLDivElement | null = null;   // bubbles being filled by the live transcript
  private vBot: HTMLDivElement | null = null;

  constructor(host: HTMLElement, base: string, private slug: string, key: string, private page: boolean) {
    this.api = new ChatApi(base, slug, key);
    this.root = host.attachShadow({ mode: "open" });
    const saved = localStorage.getItem(`sb.lang.${slug}`);
    this.lang = saved === "en" || saved === "hi" ? saved : null;
  }

  private get t() { return T[this.lang ?? "en"]; }
  private get color() { return this.cfg.widget.primary_color; }

  async init() {
    try {
      this.cfg = await this.api.config();
    } catch (e) {
      console.warn("[SupportBot]", e instanceof Error ? e.message : e);
      if (this.page) this.root.append(el("div", "err", T.en.offline));
      return;
    }
    const style = el("style");
    style.textContent = css(this.color, this.cfg.widget.position);
    this.root.append(style);
    this.buildPanel();
    if (this.page) {
      this.panel.classList.add("page");
      this.open();
    } else {
      this.buildLauncher();
      this.panel.hidden = true;
      if (this.cfg.widget.open_on_load) this.open();
    }
  }

  private buildLauncher() {
    const b = el("button", "launcher");
    b.setAttribute("aria-label", this.cfg.widget.launcher_text);
    b.innerHTML = CHAT_ICON; // static SVG constant, no user data
    if (this.cfg.widget.show_launcher_text) b.append(el("span", "", this.cfg.widget.launcher_text));
    b.onclick = () => (this.panel.hidden ? this.open() : this.close());
    this.launcher = b;
    this.root.append(b);
  }

  private buildPanel() {
    const p = el("div", "panel");
    p.setAttribute("role", "dialog");
    const head = el("div", "head");
    if (this.cfg.avatar_url && /^https?:\/\//.test(this.cfg.avatar_url)) {
      const img = el("img");
      img.src = this.cfg.avatar_url;
      img.alt = "";
      head.append(img);
    }
    const t = el("div", "t");
    t.append(el("div", "n", this.cfg.widget.title || this.cfg.bot.name));
    if (this.cfg.widget.subtitle) t.append(el("div", "s", this.cfg.widget.subtitle));
    head.append(t);
    if (this.cfg.languages.includes("hi")) {
      const lang = el("div", "lang");
      for (const [code, label] of [["en", "EN"], ["hi", "हिंदी"]] as const) {
        const b = el("button", (this.lang ?? "en") === code ? "on" : "", label);
        b.onclick = () => this.setLang(code, lang);
        lang.append(b);
      }
      head.append(lang);
    }
    if (!this.page) {
      const x = el("button", "x", "×");
      x.setAttribute("aria-label", this.t.close);
      x.onclick = () => this.close();
      head.append(x);
    }
    this.log = el("div", "log");
    this.log.setAttribute("aria-live", "polite");
    const form = el("form");
    this.input = el("input");
    this.input.maxLength = 2000;
    this.input.placeholder = this.t.placeholder;
    this.input.setAttribute("aria-label", this.t.placeholder);
    this.sendBtn = el("button", "", this.t.send);
    this.sendBtn.type = "submit";
    form.append(this.input);
    if (this.cfg.voice?.enabled && navigator.mediaDevices && window.AudioWorkletNode) {
      const mic = el("button", "mic");
      mic.type = "button";
      mic.innerHTML = MIC_ICON; // static SVG constant
      mic.title = mic.ariaLabel = this.t.talk;
      mic.onclick = () => this.toggleCall();
      this.micBtn = mic;
      form.append(mic);
    }
    form.append(this.sendBtn);
    form.onsubmit = (e) => { e.preventDefault(); this.send(this.input.value); };
    p.append(head, this.log);
    if (this.cfg.disclaimer) p.append(el("div", "disc", this.cfg.disclaimer));
    this.callBar = el("div", "call");
    this.callBar.hidden = true;
    p.append(this.callBar, form);
    this.panel = p;
    this.root.append(p);
  }

  private setLang(code: Lang, box: HTMLElement) {
    this.lang = code;
    localStorage.setItem(`sb.lang.${this.slug}`, code);
    box.querySelectorAll("button").forEach((b, i) => b.classList.toggle("on", (i === 0 ? "en" : "hi") === code));
    this.input.placeholder = this.t.placeholder;
    this.sendBtn.textContent = this.t.send;
    const greet = this.log.querySelector<HTMLElement>("[data-greeting]");
    if (greet) { greet.replaceChildren(renderMarkdown(this.greeting())); }
  }

  private greeting() { return this.cfg.greeting[this.lang ?? "en"] || this.cfg.greeting.en || ""; }

  private async open() {
    this.panel.hidden = false;
    if (this.launcher) this.launcher.hidden = window.innerWidth <= 480;
    if (!this.started) {
      this.started = true;
      await this.startSession(true);
    }
    this.input.focus();
  }

  private close() {
    this.panel.hidden = true;
    if (this.launcher) this.launcher.hidden = false;
  }

  private async startSession(loadHistory: boolean) {
    try {
      const resumed = await this.api.start(visitorId(this.slug), this.lang);
      this.log.replaceChildren();
      const greet = this.addBot({ id: null, role: "assistant", text: this.greeting() }, false);
      greet.dataset.greeting = "1";
      this.stopLive();
      this.lastId = 0;
      if (resumed && loadHistory) {
        const h = await this.api.history();
        for (const m of h.messages) {
          this.seen(m.id);
          if (m.role === "user") this.addUser(m.text);
          else if (m.role === "system") this.addSystem(m.text);
          else this.addBot(m, m.role === "assistant");
        }
        if (!h.messages.length) this.addQuickReplies();
        if (h.mode === "human") this.startLive();
      } else this.addQuickReplies();
      this.scroll();
    } catch (e) {
      this.started = false;
      this.error(e);
    }
  }

  private addQuickReplies() {
    if (!this.cfg.quick_replies.length) return;
    const box = el("div", "qr");
    for (const q of this.cfg.quick_replies) {
      const b = el("button", "", q.label);
      b.onclick = () => { box.remove(); this.send(q.text || q.label); };
      box.append(b);
    }
    this.log.append(box);
  }

  private seen(id: number | null | undefined) {
    if (id && id > this.lastId) this.lastId = id;
  }

  private addSystem(text: string) {
    this.log.append(el("div", "sys", text));
  }

  /** A person is handling the chat: keep a stream open for their replies until it goes back to the bot. */
  private startLive() {
    if (this.live) return;
    const ctrl = new AbortController();
    this.live = ctrl;
    (async () => {
      let fails = 0;
      while (!ctrl.signal.aborted) {
        let human = true;
        try {
          await this.api.events(this.lastId, (event, data) => {
            if (event === "message" && data.id > this.lastId) {
              this.seen(data.id);
              data.role === "system" ? this.addSystem(data.text) : this.addBot(data as ChatMessage, false, true);
              this.scroll();
            } else if (event === "mode") human = data.mode === "human";
            else if (event === "done") this.seen(data.after);
          }, ctrl.signal);
          fails = 0;
        } catch (e) {
          if (ctrl.signal.aborted || (e instanceof ApiError && [401, 403, 404].includes(e.status))) break;
          fails++;
          await new Promise((r) => setTimeout(r, Math.min(30000, 2000 * fails)));
        }
        if (!human) break;
      }
      if (this.live === ctrl) this.live = null;
    })();
  }

  private stopLive() {
    this.live?.abort();
    this.live = null;
  }

  private addUser(text: string) {
    const m = el("div", "m me");
    m.append(renderMarkdown(text));
    this.log.append(m);
  }

  private addBot(msg: ChatMessage, withExtras: boolean, operator = msg.role === "operator"): HTMLDivElement {
    const m = el("div", operator ? "m bot op" : "m bot");
    if (operator) m.append(el("div", "who", this.t.agent));
    m.append(renderMarkdown(msg.text));
    if (withExtras) this.decorate(m, msg);
    this.log.append(m);
    return m;
  }

  private decorate(m: HTMLDivElement, msg: ChatMessage) {
    if (msg.record?.ref_code) m.append(this.tokenCard(msg.record));
    if (msg.citations?.length) {
      const chips = el("div", "chips");
      for (const c of msg.citations) chips.append(el("span", "chip", `[${c.n}] ${c.title}${c.page ? ` p.${c.page}` : ""}`));
      m.append(chips);
    }
    if (msg.buttons?.length) m.append(this.buttons(msg.buttons));
    if (msg.id) m.append(this.feedback(msg.id, msg.feedback ?? null));
  }

  private buttons(list: Button[]) {
    const box = el("div", "btns");
    for (const b of list) {
      const btn = el("button", b.payload.startsWith("confirm:") ? "primary" : "", b.label);
      btn.onclick = () => {
        box.querySelectorAll("button").forEach((x) => (x.disabled = true));
        if (this.call) this.call.confirm(b.payload);
        else this.send(b.label, b.payload);
      };
      box.append(btn);
    }
    return box;
  }

  private tokenCard(r: TokenRecord) {
    const card = el("div", "token");
    card.append(el("div", "l", this.t.token), el("div", "v", r.ref_code!));
    const pairs = r.lines ?? Object.entries(r.fields ?? {}).filter(([k, v]) => v !== null && v !== "" && !/token|ticket/.test(k)).slice(0, 5)
      .map(([k, v]) => [k.replace(/_/g, " "), String(v)]);
    const lines = pairs.map(([k, v]) => `${k}: ${v}`);
    if (lines.length) card.append(el("div", "d", lines.join(" · ")));
    const actions = el("div", "a");
    const copy = el("button", "", this.t.copy);
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(r.ref_code!); copy.textContent = this.t.copied; } catch { /* clipboard blocked */ }
    };
    const img = el("button", "", this.t.image);
    img.onclick = () => downloadTokenImage(this.cfg.bot.name, r.ref_code!, lines, this.color);
    actions.append(copy, img);
    card.append(actions);
    return card;
  }

  private feedback(id: number, current: number | null) {
    const box = el("div", "fb");
    const mk = (v: 1 | -1, label: string, icon: string) => {
      const b = el("button", current === v ? "on" : "", icon);
      b.setAttribute("aria-label", label);
      b.onclick = async () => {
        const next = b.classList.contains("on") ? 0 : v;
        try {
          await this.api.feedback(id, next);
          box.querySelectorAll("button").forEach((x) => x.classList.remove("on"));
          if (next) b.classList.add("on");
        } catch { /* ignore */ }
      };
      return b;
    };
    box.append(mk(1, "Helpful", "👍"), mk(-1, "Not helpful", "👎"));
    return box;
  }

  private typing(label: string) {
    let t = this.log.querySelector<HTMLDivElement>(".typing");
    if (!t) { t = el("div", "typing"); this.log.append(t); }
    t.replaceChildren(el("i"), el("i"), el("i"), ` ${label}…`);
    this.scroll();
    return t;
  }

  private error(e: unknown) {
    const msg = e instanceof ApiError && e.status !== 500 ? e.message : this.t.error;
    this.log.append(el("div", "err", msg));
    this.scroll();
  }

  private scroll() { this.log.scrollTop = this.log.scrollHeight; }

  private async send(text: string, payload: string | null = null, retried = false): Promise<void> {
    text = text.trim();
    if (text && this.call && !payload) {
      this.input.value = "";
      this.call.text(text);
      return;
    }
    if (!text || this.busy) return;
    this.busy = true;
    this.sendBtn.disabled = true;
    if (!retried) {
      this.input.value = "";
      this.log.querySelectorAll(".qr").forEach((q) => q.remove());
      this.addUser(text);
    }
    const typing = this.typing(this.t.typing);
    let bubble: HTMLDivElement | null = null;
    let streamed = "";
    try {
      await this.api.send(text, payload, this.lang, (event, data) => {
        if (event === "token") {
          streamed += data.t;
          if (!bubble) { bubble = el("div", "m bot"); this.log.insertBefore(bubble, typing); }
          bubble.textContent = streamed;
          this.scroll();
        } else if (event === "tool") {
          if (data.status === "running") this.typing(`${this.t.checking}`);
        } else if (event === "message") {
          this.seen(data.id);
          if (data.mode === "human") this.startLive();
          if (!data.text) return; // stored for the operator; no bot reply
          const m = bubble ?? el("div", "m bot");
          m.replaceChildren(renderMarkdown(data.text));
          this.decorate(m, data as ChatMessage);
          if (!bubble) this.log.insertBefore(m, typing);
          this.scroll();
        } else if (event === "error") {
          this.error(new Error(data.message));
        }
      });
    } catch (e) {
      if (e instanceof ApiError && e.code === "invalid_session" && !retried) {
        typing.remove();
        this.busy = false;
        await this.startSession(false);
        return this.send(text, payload, true);
      }
      this.error(e);
    } finally {
      typing.remove();
      this.busy = false;
      this.sendBtn.disabled = false;
    }
  }
  // ---------- voice call (decision 72) ----------
  private async toggleCall() {
    if (this.call) { this.call.stop(); return; }
    if (!this.api.token) await this.startSession(false);
    if (!this.api.token) return;
    this.log.querySelectorAll(".qr").forEach((q) => q.remove());
    const call = new VoiceCall(wsUrl(this.api.base, `/api/v1/bots/${this.slug}/voice`), { key: this.api.key, session_token: this.api.token },
      (e) => this.onVoice(e), (st, why) => this.onCallState(st, why), new URL("/voice-worklet.js", this.api.base).toString());
    this.call = call;
    this.onCallState("connecting");
    await call.begin();
  }

  private onCallState(st: VoiceState, why?: string) {
    const bar = this.callBar!;
    if (st === "ended") {
      this.call = null;
      bar.hidden = true;
      clearInterval(Number(bar.dataset.timer || 0));
      this.micBtn?.classList.remove("on");
      this.vUser = this.vBot = null;
      this.log.querySelector(".typing")?.remove();
      const known = why ? CALL_ENDED_TEXT[why] : undefined;
      const msg = known ? known[this.lang ?? "en"] : this.t.callEnded;
      if (known && why !== "time" || why === "error") this.log.append(el("div", "err", why === "error" ? this.t.error : msg));
      else this.addSystem(msg);
      this.scroll();
      return;
    }
    bar.hidden = false;
    const label = el("span", "f", st === "live" ? this.t.live : this.t.connecting);
    const end = el("button", "", this.t.end);
    end.onclick = () => this.call?.stop();
    const tm = el("span", "tm");
    bar.replaceChildren(el("span", "dot"), label, tm, end);
    if (st === "live") {
      let left = (this.cfg.voice?.max_minutes ?? 5) * 60;
      const tick = () => { tm.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`; left = Math.max(0, left - 1); };
      tick();
      bar.dataset.timer = String(setInterval(tick, 1000));
    }
  }

  private onVoice(e: VoiceEvent) {
    if (e.type === "transcript") {
      if (e.role === "user") {
        if (!this.vUser) { this.vUser = el("div", "m me"); this.log.append(this.vUser); this.vBot = null; }
        this.vUser.textContent = (this.vUser.textContent || "") + e.text;
      } else {
        this.log.querySelector(".typing")?.remove();
        if (!this.vBot) { this.vBot = el("div", "m bot"); this.log.append(this.vBot); }
        this.vUser = null;
        this.vBot.textContent = (this.vBot.textContent || "") + e.text;
      }
    } else if (e.type === "tool" && e.status === "running") {
      this.typing(this.t.checking);
    } else if (e.type === "tool") {
      this.log.querySelector(".typing")?.remove();
    } else if (e.type === "buttons") {
      this.log.querySelectorAll(".btns").forEach((b) => b.querySelectorAll("button").forEach((x) => (x.disabled = true)));
      if (e.buttons?.length) this.botBubble().append(this.buttons(e.buttons));
    } else if (e.type === "record" && e.record?.ref_code) {
      this.botBubble().append(this.tokenCard(e.record));
    } else if (e.type === "turn_end") {
      this.vUser = this.vBot = null;
    } else if (e.type === "error") {
      this.log.append(el("div", "err", e.message || this.t.error));
    }
    this.scroll();
  }

  private botBubble(): HTMLDivElement {
    if (!this.vBot) { this.vBot = el("div", "m bot"); this.log.append(this.vBot); }
    return this.vBot;
  }
}

// currentScript is only set while this file first executes, so capture it now.
const CURRENT = document.currentScript as HTMLScriptElement | null;

function boot() {
  const script = CURRENT ?? document.querySelector<HTMLScriptElement>("script[src*='widget.js']");
  if (!script) return;
  const ds = script.dataset;
  const page = ds.mode === "page";
  let slug = ds.bot ?? "";
  let key = ds.key ?? "";
  if (page) {
    const m = /\/c\/([a-z0-9-]+)/.exec(location.pathname);
    slug = slug || (m ? m[1] : "");
    key = key || new URLSearchParams(location.search).get("k") || "";
  }
  if (!slug || !key) { console.warn("[SupportBot] data-bot and data-key are required"); return; }
  const base = ds.api ?? new URL(script.src, location.href).origin;
  const host = document.createElement("div");
  host.id = "supportbot-widget";
  document.body.append(host);
  new Widget(host, base, slug, key, page).init();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
else boot();
