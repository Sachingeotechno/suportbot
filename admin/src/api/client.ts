// Thin fetch wrapper: bearer token, X-Org-Id, silent refresh on 401, error envelope.

const ACCESS = "sb.access";
const REFRESH = "sb.refresh";
const ORG = "sb.org";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields: Record<string, string> = {},
  ) {
    super(message);
  }
}

export const tokens = {
  get access() {
    return localStorage.getItem(ACCESS);
  },
  get refresh() {
    return localStorage.getItem(REFRESH);
  },
  set(access: string, refresh: string) {
    localStorage.setItem(ACCESS, access);
    localStorage.setItem(REFRESH, refresh);
  },
  clear() {
    localStorage.removeItem(ACCESS);
    localStorage.removeItem(REFRESH);
  },
};

export const currentOrg = {
  get: () => localStorage.getItem(ORG),
  set: (id: string | null) => (id ? localStorage.setItem(ORG, id) : localStorage.removeItem(ORG)),
};

let refreshing: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  const rt = tokens.refresh;
  if (!rt) return false;
  refreshing ??= fetch("/api/admin/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: rt }),
  })
    .then(async (r) => {
      if (!r.ok) return false;
      const t = await r.json();
      tokens.set(t.access_token, t.refresh_token);
      return true;
    })
    .finally(() => (refreshing = null));
  return refreshing;
}

export let onUnauthorized: () => void = () => {};
export function setOnUnauthorized(fn: () => void) {
  onUnauthorized = fn;
}

type Opts = { method?: string; body?: unknown; org?: boolean; form?: FormData };

export async function api<T>(path: string, { method = "GET", body, org = false, form }: Opts = {}, retry = true): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (tokens.access) headers.Authorization = `Bearer ${tokens.access}`;
  const orgId = currentOrg.get();
  if (org && orgId) headers["X-Org-Id"] = orgId;

  const res = await fetch(`/api/admin${path}`, {
    method,
    headers,
    body: form ?? (body === undefined ? undefined : JSON.stringify(body)),
  });

  if (res.status === 401 && retry && !path.startsWith("/auth/login")) {
    if (await tryRefresh()) return api<T>(path, { method, body, org, form }, false);
    tokens.clear();
    onUnauthorized();
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText, e.fields ?? {});
  }
  return data as T;
}

export type SSEHandler = (event: string, data: any) => void;

/** POST that streams Server-Sent Events back (EventSource cannot POST or send headers). */
export async function streamSSE(path: string, body: unknown, onEvent: SSEHandler, signal?: AbortSignal, retry = true): Promise<void> {
  const headers: Record<string, string> = { "Content-Type": "application/json", Accept: "text/event-stream" };
  if (tokens.access) headers.Authorization = `Bearer ${tokens.access}`;
  const orgId = currentOrg.get();
  if (orgId) headers["X-Org-Id"] = orgId;
  const res = await fetch(`/api/admin${path}`, { method: "POST", headers, body: JSON.stringify(body), signal });
  if (res.status === 401 && retry && (await tryRefresh())) return streamSSE(path, body, onEvent, signal, false);
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => ({}));
    const e = data?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText, e.fields ?? {});
  }
  await pumpSSE(res.body, onEvent);
}

/** GET an SSE stream with auth headers (EventSource cannot send them). Resolves when the server ends it. */
export async function getSSE(path: string, onEvent: SSEHandler, signal?: AbortSignal, retry = true): Promise<void> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (tokens.access) headers.Authorization = `Bearer ${tokens.access}`;
  const orgId = currentOrg.get();
  if (orgId) headers["X-Org-Id"] = orgId;
  const res = await fetch(`/api/admin${path}`, { headers, signal });
  if (res.status === 401 && retry && (await tryRefresh())) return getSSE(path, onEvent, signal, false);
  if (!res.ok || !res.body) throw new ApiError(res.status, "error", res.statusText);
  await pumpSSE(res.body, onEvent);
}

async function pumpSSE(body: ReadableStream<Uint8Array>, onEvent: SSEHandler) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      onEvent(event, data ? JSON.parse(data) : {});
    }
  }
}
