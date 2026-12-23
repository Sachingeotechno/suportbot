// Public chat API client (design §10). No dependencies.

export interface Button { label: string; payload: string }
export interface Citation { n: number; title: string; page?: number | null }
export interface TokenRecord { ref_code: string | null; fields?: Record<string, unknown>; lines?: [string, string][]; message?: string | null }
export interface ChatMessage {
  id: number | null;
  role: "user" | "assistant" | "operator" | "system";
  text: string;
  citations?: Citation[];
  buttons?: Button[];
  record?: TokenRecord | null;
  feedback?: number | null;
}
export interface BotConfig {
  bot: { name: string; slug: string };
  avatar_url: string | null;
  widget: { title: string | null; subtitle: string | null; primary_color: string; position: "right" | "left"; launcher_text: string; show_launcher_text: boolean; open_on_load: boolean };
  greeting: Record<string, string>;
  quick_replies: { label: string; text?: string | null }[];
  languages: string[];
  disclaimer: string;
  voice?: { enabled: boolean; max_minutes: number };
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

export class ChatApi {
  token: string | null = null;
  conversationId: string | null = null;

  constructor(readonly base: string, private slug: string, readonly key: string) {}

  private headers(extra: Record<string, string> = {}): Record<string, string> {
    return { "X-Bot-Key": this.key, ...extra };
  }

  private async json<T>(path: string, init: RequestInit = {}): Promise<T> {
    const res = await fetch(this.base + path, init);
    if (res.status === 204) return undefined as T;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError(res.status, data?.error?.code ?? "error", data?.error?.message ?? res.statusText);
    return data as T;
  }

  config(): Promise<BotConfig> {
    return this.json(`/api/v1/bots/${this.slug}/config`, { headers: this.headers() });
  }

  async start(visitorId: string, lang: string | null): Promise<boolean> {
    const r = await this.json<{ session_token: string; conversation_id: string; resumed: boolean }>(`/api/v1/bots/${this.slug}/sessions`, {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ visitor_id: visitorId, ...(lang ? { lang } : {}), metadata: { page: location.pathname.slice(0, 200) } }),
    });
    this.token = r.session_token;
    this.conversationId = r.conversation_id;
    return r.resumed;
  }

  history(): Promise<{ messages: ChatMessage[]; lang: string | null; mode?: string }> {
    return this.json(`/api/v1/bots/${this.slug}/sessions/${this.conversationId}/messages`, {
      headers: this.headers({ "X-Session-Token": this.token ?? "" }),
    });
  }

  feedback(messageId: number, value: number): Promise<void> {
    return this.json(`/api/v1/messages/${messageId}/feedback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_token: this.token, value }),
    });
  }

  /** POST a message and stream SSE events back. */
  async send(text: string, payload: string | null, lang: string | null, onEvent: (event: string, data: any) => void): Promise<void> {
    const res = await fetch(`${this.base}/api/v1/bots/${this.slug}/messages`, {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json", Accept: "text/event-stream" }),
      body: JSON.stringify({ session_token: this.token, text, ...(payload ? { payload } : {}), ...(lang ? { lang } : {}) }),
    });
    await readSSE(res, onEvent);
  }

  /** Operator/system messages after `after`, and mode changes. The server ends the stream after ~50 s. */
  async events(after: number, onEvent: (event: string, data: any) => void, signal: AbortSignal): Promise<void> {
    const res = await fetch(`${this.base}/api/v1/bots/${this.slug}/sessions/${this.conversationId}/events?after=${after}`, {
      headers: this.headers({ "X-Session-Token": this.token ?? "", Accept: "text/event-stream" }),
      signal,
    });
    await readSSE(res, onEvent);
  }
}

async function readSSE(res: Response, onEvent: (event: string, data: any) => void): Promise<void> {
    if (!res.ok || !res.body) {
      const data = await res.json().catch(() => ({}));
      throw new ApiError(res.status, data?.error?.code ?? "error", data?.error?.message ?? res.statusText);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const block = buf.slice(0, i);
        buf = buf.slice(i + 2);
        let event = "message", data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) event = line.slice(7);
          else if (line.startsWith("data: ")) data += line.slice(6);
        }
        onEvent(event, data ? JSON.parse(data) : {});
      }
    }
}
