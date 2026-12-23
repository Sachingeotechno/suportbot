// k6 load test (design §15 phase 6): 100 concurrent widget chats against the full stack.
//
//   docker compose -f docker-compose.yml -f loadtest/compose.loadtest.yml up -d api
//   docker run --rm -i --network support-bot_default -e LT_EMAIL=... -e LT_PASSWORD=... \
//     -v "$PWD/loadtest:/lt" grafana/k6 run /lt/chat.js
//
// setup() creates a bot from the hospital template on the offline model (platform latency, not
// LLM latency), publishes it and makes a widget key. Each virtual user then opens a chat session
// and sends 3 messages with think time. First-token latency comes from the server's
// supportbot_chat_first_token_seconds histogram (difference before/after the run); the k6
// http_req_duration of a chat message is the full reply time (an upper bound).
import http from "k6/http";
import { check, sleep } from "k6";
import { Trend } from "k6/metrics";

const BASE = __ENV.LT_BASE || "http://web";             // nginx, like a browser
const METRICS = __ENV.LT_METRICS || "http://api:8000/metrics";
const ORIGIN = __ENV.LT_ORIGIN || "http://localhost:8080"; // a PUBLIC_ORIGINS entry
const VUS = Number(__ENV.LT_VUS || 100);
const reply = new Trend("chat_reply_ms", true);

export const options = {
  scenarios: { chats: { executor: "constant-vus", vus: VUS, duration: __ENV.LT_DURATION || "2m" } },
  thresholds: { chat_reply_ms: ["p(95)<6000"], checks: ["rate>0.99"] },
  setupTimeout: "120s",
};

const QUESTIONS = ["What are the OPD timings?", "Is parking available?", "Which departments do you have?",
                   "How do I book an appointment?", "Do you have a cardiology department?", "Where is the hospital?"];

function json(r) { try { return r.json(); } catch (e) { return {}; } }

function histogram(text, name, label) {
  const buckets = {}; let count = 0;
  for (const line of text.split("\n")) {
    if (!line.startsWith(name) || !line.includes(label)) continue;
    const m = line.match(/le="([^"]+)"\} ([0-9.e+]+)/);
    if (line.startsWith(name + "_bucket") && m) buckets[m[1]] = Number(m[2]);
    if (line.startsWith(name + "_count")) count = Number(line.split(" ").pop());
  }
  return { buckets, count };
}

export function setup() {
  const login = http.post(`${BASE}/api/admin/auth/login`, JSON.stringify({ email: __ENV.LT_EMAIL, password: __ENV.LT_PASSWORD }),
                          { headers: { "Content-Type": "application/json" } });
  if (login.status !== 200) throw new Error(`login failed: ${login.status}`);
  const token = json(login).access_token;
  const me = json(http.get(`${BASE}/api/admin/auth/me`, { headers: { Authorization: `Bearer ${token}` } }));
  const h = { Authorization: `Bearer ${token}`, "X-Org-Id": me.memberships[0].org_id, "Content-Type": "application/json" };
  const slug = `loadtest-${Date.now()}`;
  const fake = { provider: "fake", model: "fake-1" };
  const bot = json(http.post(`${BASE}/api/admin/bots/from-template/hospital`, JSON.stringify({
    slug, name: "Load test", sample_data: true, config: { llm: fake, embedding: { provider: "fake", model: "fake-embed" } } }), { headers: h }));
  http.post(`${BASE}/api/admin/bots/${bot.id}/knowledge`, { kind: "qa", question: "What are the OPD timings?",
    answer: "OPD runs Monday to Saturday, 9 am to 2 pm." }, { headers: { Authorization: h.Authorization, "X-Org-Id": h["X-Org-Id"] } });
  sleep(5); // worker indexes the Q&A
  const pub = http.post(`${BASE}/api/admin/bots/${bot.id}/publish`, "{}", { headers: h });
  if (pub.status !== 201) throw new Error(`publish failed: ${pub.status} ${pub.body}`);
  const key = json(http.post(`${BASE}/api/admin/bots/${bot.id}/api-keys`, JSON.stringify({ kind: "public_widget", allowed_origins: [] }), { headers: h })).key;
  const before = http.get(METRICS, { headers: __ENV.METRICS_TOKEN ? { Authorization: `Bearer ${__ENV.METRICS_TOKEN}` } : {} }).body;
  return { slug, key, botId: bot.id, adminHeaders: h, before };
}

export default function (data) {
  const h = { "X-Bot-Key": data.key, Origin: ORIGIN, "Content-Type": "application/json" };
  const s = http.post(`${BASE}/api/v1/bots/${data.slug}/sessions`, JSON.stringify({ visitor_id: `lt_${__VU}_${__ITER}_${Date.now()}` }), { headers: h });
  if (!check(s, { "session 200": (r) => r.status === 200 })) { sleep(1); return; }
  const tok = json(s).session_token;
  for (let i = 0; i < 3; i++) {
    const q = QUESTIONS[(__VU + __ITER + i) % QUESTIONS.length];
    const r = http.post(`${BASE}/api/v1/bots/${data.slug}/messages`, JSON.stringify({ session_token: tok, text: q }),
                        { headers: { ...h, Accept: "text/event-stream" }, timeout: "30s", tags: { name: "chat_message" } });
    check(r, { "reply 200": (x) => x.status === 200, "has message": (x) => x.body && x.body.includes("event: message") });
    reply.add(r.timings.duration);
    sleep(1 + Math.random() * 2); // think time
  }
}

export function teardown(data) {
  const after = http.get(METRICS, { headers: __ENV.METRICS_TOKEN ? { Authorization: `Bearer ${__ENV.METRICS_TOKEN}` } : {} }).body;
  const name = "supportbot_chat_first_token_seconds", label = 'channel="widget"';
  const a = histogram(after, name, label), b = histogram(data.before, name, label);
  const n = a.count - b.count;
  let p95 = null;
  for (const le of Object.keys(a.buckets).sort((x, y) => (x === "+Inf" ? 1 : y === "+Inf" ? -1 : Number(x) - Number(y)))) {
    if (a.buckets[le] - (b.buckets[le] || 0) >= 0.95 * n) { p95 = le; break; }
  }
  console.log(`FIRST TOKEN (server histogram, widget): ${n} replies, p95 <= ${p95} s`);
  http.patch(`${BASE}/api/admin/bots/${data.botId}`, JSON.stringify({ status: "paused" }), { headers: data.adminHeaders });
}
