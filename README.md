# SupportBot

A multi-tenant, no-code support bot platform: admins configure a bot (persona, documents,
data tables, actions) and it answers from that data, collects details, and books/creates
records with unique tokens. Full design: [docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md).
Status: [PROGRESS.md](PROGRESS.md) · Decisions: [DECISIONS.md](DECISIONS.md).

```
backend/   FastAPI + SQLAlchemy async + Alembic (API, worker)
admin/     React + Vite + TS admin panel
docs/      system design
```

## Run with Docker

On macOS with Homebrew's Docker CLI + Colima: run `colima start` first; if `docker compose`
says "unknown command", add `"cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"]`
to `~/.docker/config.json`.

```bash
cp .env.example .env   # then set JWT_SECRET, APP_MASTER_KEY, SUPERADMIN_PASSWORD
docker compose up --build
```

Admin panel: http://localhost:8080 · API docs: http://localhost:8080/api/docs.
Sign in with `SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD`.

## Run locally (no Docker)

Needs Python 3.12 (uv fetches it), Node 20, and PostgreSQL 16 with the pgvector extension.

One-time database setup (as a Postgres superuser). The app must connect as a
**non-superuser** role, because superusers bypass row-level security:

```bash
psql -d postgres -c "CREATE ROLE supportbot LOGIN PASSWORD 'supportbot' NOSUPERUSER NOBYPASSRLS" -c "CREATE DATABASE supportbot OWNER supportbot"
```

```bash
psql -d supportbot -c "CREATE EXTENSION vector; CREATE EXTENSION pg_trgm; CREATE EXTENSION pgcrypto; CREATE EXTENSION citext;"
```

Backend (reads `backend/.env` or the environment; see `.env.example`):

```bash
cd backend && uv sync && uv run alembic upgrade head
```

```bash
cd backend && uv run python -m app.cli create-superadmin admin@example.com 'ChangeMe#123'
```

```bash
cd backend && uv run uvicorn app.main:app --reload
```

Worker:

```bash
cd backend && uv run python -m app.worker.run
```

Admin panel (proxies `/api` to `localhost:8000`):

```bash
cd admin && npm install && npm run dev
```

## Environment variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://user:pass@host/db` (non-superuser role) |
| `JWT_SECRET` | HS256 signing key for admin access tokens |
| `APP_MASTER_KEY` | Fernet key that encrypts stored secrets (LLM keys, DB passwords) |
| `SUPERADMIN_EMAIL`, `SUPERADMIN_PASSWORD` | Create the first platform super admin at startup if none exists |
| `CORS_ORIGINS` | JSON list of admin origins allowed by CORS |
| `LOGIN_RATE_LIMIT_PER_MINUTE` | Default 5 per IP |
| `SIGNUP_ENABLED` | `true` (default) lets anyone create an account, organization and bot at `/signup`; `false` closes it |
| `SIGNUP_RATE_LIMIT_PER_HOUR` | Default 5 sign-ups per IP per hour |
| `UPLOAD_DIR` | Where knowledge files are stored (Docker: `/data/uploads`) |
| `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | Optional platform-default keys for bots with no key secret |
| `PUBLIC_BASE_URL` | unset | Public https address (tunnel or domain) used for Twilio/Plivo signatures; else forwarded headers |
| `ALLOW_FAKE_LLM` | Allow the offline test model (`true` by default; set `false` in production) |
| `LLM_TIMEOUT_S` | Per-call LLM budget, default 30 |
| `PUBLIC_ORIGINS` | JSON list of origins every public widget key accepts (default `["http://localhost:8080"]`, the full-page chat) |
| `CHAT_SESSION_HOURS` | Chat session token lifetime and resume window, default 24 |
| `CHAT_MESSAGES_PER_MINUTE`, `CHAT_SESSIONS_PER_MINUTE` | Public chat limits per conversation / per IP, default 20 / 10 |
| `LIVE_STREAM_SECONDS` | How long one live SSE stream (inbox, widget handoff) stays open before the client reconnects, default 50 |
| `SMS_PROVIDER` | `console` (only option for now): SMS and OTP codes are written to the worker log |
| `WHATSAPP_GRAPH_URL` | WhatsApp Cloud API base, default `https://graph.facebook.com/v21.0` |
| `DATASOURCE_ALLOW_PRIVATE` | Let data sources reach private/local addresses (default `false`; set `true` only for an on-prem database you trust) |
| `DATASOURCE_TIMEOUT_S` | Per-query budget for external data sources, default 5 |
| `APP_ENV` | `dev` (default), `test`, or `production`: production refuses to start with a default/short `JWT_SECRET`, no `APP_MASTER_KEY`, or `ALLOW_FAKE_LLM=true` |
| `LOG_FORMAT`, `LOG_LEVEL` | `json` (default, one JSON object per line with `request_id`; phone numbers and emails masked) or `text`; level default `INFO` |
| `METRICS_TOKEN` | If set, `/metrics` needs `Authorization: Bearer <token>` |
| `DEFAULT_MONTHLY_TOKEN_BUDGET` | Platform default LLM token budget per org per month (unset or 0 = unlimited, the default) |
| `RETENTION_DEFAULT_DAYS` | Conversation retention for orgs that set none (unset = keep forever, the default) |
| `RETENTION_HOUR_UTC` | Hour after which the nightly retention job runs, default 21 (02:30 IST) |
| `WEBHOOK_MAX_ATTEMPTS` | Delivery attempts for outbound webhooks, default 5 (backoff between tries) |
| `TOTP_ISSUER` | Name shown in authenticator apps, default `SupportBot` |
| `BACKUP_PATH`, `BACKUP_INTERVAL_HOURS`, `BACKUP_KEEP_DAYS` | Backup folder on the host (default `./backups`), how often, how long to keep (24 h / 14 days) |

## Using a real model (Gemini)

1. Settings → Secrets: add a secret of kind **LLM API key** (e.g. name `gemini`).
2. Bot builder → Language model: provider **Google Gemini**, model `gemini-2.5-flash`, key secret `gemini`.
   Knowledge retrieval: provider **Google Gemini**, model `gemini-embedding-001` (uses the same key).
3. Save draft (sources re-index with the new embeddings), then try it in the Playground.

To try the platform without a key, pick **Offline test model** and **Offline test embeddings**
and upload `samples/city-care-brochure.pdf`.

## Hospital template (phase 3)

Bot builder → **Start from a template** → Hospital help desk, pick the model provider and its key
secret (or **Offline demo** for no key). This creates the bot with the entities `department`,
`doctor`, `appointment`, `enquiry`, the actions `book_appointment`, `check_appointment_status`,
`cancel_appointment`, `request_callback`, and sample departments and doctors. Upload the brochure,
then in the Playground try: "what services do you provide?", "kal OPD appointment book kar do",
then name/age, phone, and tap **Confirm**. Booking needs a real model (the offline model only
answers from documents); the **Actions → Test** panel works without one.

From the command line (as the platform; audit entries are attributed to the super admin):

```bash
docker compose exec api python -m app.cli seed-template hospital --org <org-slug> --provider gemini --secret <secret-name>
```

Templates are JSON in `backend/app/templates/`; no domain code exists elsewhere.

**GeoTechnoSoft careers** (`geotechnosoft_careers`): open jobs (the 11 roles from geotechnosoft.com/jobs plus a
"General application"), job applications `APP-YYYY-00001` (name, mobile, email, role, total and relevant experience,
current company and designation, qualification, skills, career history, city, preferred office, notice period,
optional CTC, LinkedIn/resume link, introduction; HR stages New → Shortlisted → interviews → Offered/Hired/Rejected,
private HR notes), status check and withdraw by application number + mobile, business enquiries `ENQ-YYYY-00001`,
and company knowledge (Q&A plus the careers, about and services pages). Applications are listed under
**Data → Job application**, where HR updates the status. Test: `tests/test_template_careers.py`.

Knowledge is live: a bot published while its sources are still loading starts using them as soon as they are
ready, with no second publish.

## Website widget and public API (phase 4)

1. Publish the bot and set its status to **live** (an unpublished or paused bot answers 404).
2. **Channels** page → widget look (title, colour, side, launcher text), then **Create key**
   (public widget key) and add each website that may embed it, e.g. `https://www.cityhospital.in`.
   The key is shown once.
3. Paste the embed code before `</body>` on the website:

```html
<script src="https://<your-host>/widget.js" data-bot="<bot-slug>" data-key="pk_live_…" defer></script>
```

A full-page chat (for a QR code or WhatsApp bio) is at `https://<your-host>/c/<bot-slug>?k=pk_live_…`.

Try it locally: `samples/embed-demo.html` is a plain page with hostile CSS. Replace the slug and key,
add `http://localhost:8090` to the key's websites, then serve it:

```bash
docker run --rm -p 8090:80 -v "$PWD/samples:/usr/share/nginx/html:ro" nginx:1.27-alpine
```

and open http://localhost:8090/embed-demo.html. Served on any other port, the widget does not
appear (the key rejects that origin with 403).

Public API (`/api/v1`, header `X-Bot-Key`): `GET /bots/{slug}/config`, `POST /bots/{slug}/sessions`
→ `session_token`, `POST /bots/{slug}/messages` (SSE with `Accept: text/event-stream`, else JSON),
`GET /bots/{slug}/sessions/{id}/messages` (header `X-Session-Token`), `POST /messages/{id}/feedback`.
Server keys (`sk_live_…`, org admins only) skip the origin check, for calling the API from a backend.

Build the widget on its own: `cd widget && npm install && npm run build` (fails above 50 KB).

## Operations (phase 5)

- **Conversations** (operator+): live inbox (Postgres LISTEN/NOTIFY → SSE), chats waiting for a
  person on top, a badge in the menu with the waiting count, browser notification on a new handoff.
  *Take over* → the bot goes silent and you reply; *Hand back to bot* returns it. Only the assigned
  operator (or an org admin) can reply. The widget shows operator replies live.
- **Handoff by the bot**: set `handoff.enabled` in the bot config (on in the school template) and the
  bot gets a `handoff_to_human` tool it uses when the visitor asks for a person, is upset, or needs help the bot cannot give.
- **Analytics** (viewer+): conversations, bookings (records created by the bot), resolution and
  handoff rate, feedback, tokens and cost; bookings or conversations per day in the bot's timezone;
  top first questions; unanswered and 👎 replies with *Answer* (becomes a Q&A pair) or *Dismiss*.
- **Templates**: hospital, school (visit booking `VIS-…`, admission enquiry `ADM-…`) and govt office
  (grievance `GRV-…` with SMS). **Export/import** a bot as JSON in the same format
  (`supportbot.bot/v1`); secret names are stripped; org admins can include catalogue records.
- **Data sources** (org admin writes, editor reads): read-only PostgreSQL (one `SELECT` with
  `:param`s, READ ONLY transaction, statement timeout, row limit) or REST GET (`{param}` in the path,
  bearer/header token, `result_path`). Use them in an action of type *External data source*.
  Private addresses are refused unless `DATASOURCE_ALLOW_PRIVATE=true`.
- **OCR**: upload images (PNG/JPG/WebP) or scanned PDFs to the knowledge base; the bot's Gemini
  model transcribes them (needs a Gemini key on the bot).
- **SMS**: notify steps accept `{"type":"notify","channel":"sms","to_field":"phone","template":"…"}`;
  actions can require `"verify_otp":{"field":"phone"}` (6-digit code, 5 min, 3 tries). With
  `SMS_PROVIDER=console` messages appear in `docker compose logs worker`.
- **WhatsApp** (Channels page, org admin): add two secrets — the access token (`api_token`) and the
  Meta app secret (`webhook_secret`) — then the phone number ID. Paste the shown callback URL
  (`/api/v1/webhooks/whatsapp`) and verify token into the Meta app and subscribe to `messages`.
  Requests are checked with `X-Hub-Signature-256`. Tested with mocks only so far.
- **Webhooks** to outside systems: see *Hardening* below.

## Hardening (phase 6)

- **Monitoring.** `GET /health` (also through nginx) reports the database, migration, job queue and
  worker heartbeat: `ok`, `degraded` (no worker heartbeat in 2 min) or HTTP 503 (database down).
  `GET /metrics` on the api container (port 8000, **not** proxied by nginx) serves Prometheus text:
  request count/latency by route template, chat first-token and full-reply latency, LLM tokens and
  errors, budget blocks, job results, queue gauges. Set `METRICS_TOKEN` to require a bearer token.
  Logs are JSON lines with a `request_id` (also returned as `X-Request-Id`); PII is masked.
- **Cost budget.** Each org has a monthly LLM token budget (`settings.monthly_token_budget`, set by a
  super admin on *Organizations & users*, else `DEFAULT_MONTHLY_TOKEN_BUDGET`). Usage is counted per
  UTC month; once over, bots answer with their fallback message and the playground shows
  `budget_exceeded`. Org admins see usage on the same page; `GET /api/admin/orgs/{id}/usage`.
- **Retention.** Org admins set *Delete conversations after N days*. A nightly worker job deletes
  older conversations and messages (not chats a person is handling), unlinks records from them
  (bookings are kept), deletes contacts left with nothing, and writes a `retention.purge` audit row.
  It also prunes finished jobs > 30 days, expired refresh tokens and webhook logs > 90 days.
- **Two-factor login (optional, per user).** *My account* (click your email in the header) → set
  up with any authenticator app (TOTP, 6 digits, 30 s). Login then asks for the code. An org admin
  (or super admin) can reset it from *Organizations & users*.
- **Outbound webhooks.** A notify step `{"type":"notify","url":"https://…","secret":"<webhook_secret name>"}`
  POSTs `{event, entity, ref_code, record_id, data}` after the record is written, with headers
  `X-SupportBot-Event`, `X-SupportBot-Delivery`, `X-SupportBot-Timestamp` and
  `X-SupportBot-Signature: sha256=HMAC_SHA256(secret, "<timestamp>.<body>")`. Up to
  `WEBHOOK_MAX_ATTEMPTS` tries with backoff; private addresses are refused. The *Actions* page shows
  a delivery log (status, response, error) with *Resend*.
- **Backups.** The `backup` service runs `pg_dump -Fc` (as the postgres superuser, because forced
  RLS hides rows from the table owner) plus a tarball of knowledge uploads, row counts and SHA-256
  checksums, every `BACKUP_INTERVAL_HOURS` into `BACKUP_PATH`, keeping `BACKUP_KEEP_DAYS`.

  ```bash
  docker compose exec backup /scripts/backup.sh
  ```

  ```bash
  docker compose exec backup /scripts/verify.sh
  ```

  `verify.sh` restores the latest dump (or the one given) into a scratch database and checks row
  counts, migration, forced RLS and a vector search. To restore for real into a new database:
  `docker compose exec backup /scripts/restore.sh /backups/<file>.dump supportbot_restored`
  (restoring over the live `supportbot` needs `FORCE=1`, after stopping api and worker). Uploads:
  `tar -xzf backups/uploads-<stamp>.tar.gz` into the uploads volume. Copy `BACKUP_PATH` off the server.
- **Load test** (k6 in Docker, offline model, so it measures the platform, not Gemini):

  ```bash
  docker compose -f docker-compose.yml -f loadtest/compose.loadtest.yml up -d api
  ```

  ```bash
  docker run --rm -i --network support-bot_default -e LT_EMAIL=<editor email> -e LT_PASSWORD=<password> -v "$PWD/loadtest:/lt" grafana/k6 run /lt/chat.js
  ```

  Then `docker compose up -d api` to put the normal limits back. The script creates (and at the end
  pauses) a `loadtest-…` bot in the user's first org; it adds to that org's monthly token usage.
- **Security headers** (nginx): CSP, `X-Frame-Options: DENY` (the full-page chat `/c/` may be
  framed), `nosniff`, `Referrer-Policy`, `Permissions-Policy`, no server version. Enable the HSTS
  line in `admin/nginx-security.conf` once served over HTTPS. See `docs/SECURITY_REVIEW.md`.

### Deploy on a server (`deploy.sh`)

One script installs and updates SupportBot on a Linux server (Ubuntu/Debian):

```bash
git clone https://github.com/Sachingeotechno/suportbot.git supportbot && cd supportbot
./deploy.sh --domain bot.example.com --email you@example.com --install-docker
```

- **First run** creates `.env` (permissions 600) with random `JWT_SECRET`, `APP_MASTER_KEY`, database
  passwords and a super admin password, sets `APP_ENV=production` and `ALLOW_FAKE_LLM=false`, then prints the
  super admin login once. Back up `.env`: `APP_MASTER_KEY` is needed to read stored secrets.
- **`--domain`** adds Caddy in front (ports 80/443, automatic Let's Encrypt certificate, WebSockets for phone
  calls) and binds the app port to localhost. Point the domain's DNS at the server first. Phone webhooks then use
  `https://<domain>/api/v1/webhooks/...`. Without a domain it serves plain HTTP on `WEB_PORT` (8080).
- **Updates**: run `./deploy.sh` again. It pulls the code (`git pull --ff-only`), saves a database dump to
  `backups/pre-deploy-*.sql.gz`, rebuilds, starts the services (migrations run on API start), waits until the
  API is healthy and checks `/health`. It never overwrites `.env`; edit it and rerun to change settings.
- **Database**: nothing to do by hand. On the first start Postgres creates the database, the pgvector and other
  extensions and the app's non-superuser role (`docker/postgres/init.sh`); the API creates every table and the
  super admin. The script then checks the migration, table count, pgvector, the app role and the super admin, and
  stops with a message if any is missing. If a database from an earlier install is still there while `.env` is new,
  it stops before starting anything (put the old `.env` back, or `docker compose down -v` for a clean start).
- **Ports**: if 8080 is already used by another program, it picks the next free port (8081…) and saves it as
  `WEB_PORT`. With `--domain` it needs ports 80/443 free and stops with a message if nginx/apache holds them.
  The super admin login is printed on every run until the first one succeeds.
- **Server already runs nginx on 80/443**: `./deploy.sh --behind-proxy` skips Caddy, keeps the app on 127.0.0.1
  and writes `nginx-supportbot.conf` (WebSockets, long timeouts for calls); the script prints the commands to
  enable it and get a certificate with certbot. The mode is remembered in `.env` (`DEPLOY_PROXY=1`).
- **Change the domain**: point the new domain's DNS at the server, then `./deploy.sh --domain new.example.com`.
  It updates `DEPLOY_DOMAIN`, `PUBLIC_BASE_URL` and `CORS_ORIGINS` and rewrites the Caddy or nginx config; behind
  nginx, copy the new `nginx-supportbot.conf`, reload nginx and run certbot for the new name. Then update phone
  webhooks and website embed codes to the new address.
- Other options: `--port N` (app port, default 8080), `--no-pull`, `--no-backup`, `--help`. Needs Docker Compose 2.24 or newer (installed by
  `--install-docker`).

### Production checklist

1. `APP_ENV=production`, a random 32+ character `JWT_SECRET`, a generated `APP_MASTER_KEY`
   (keep a copy: without it stored secrets cannot be decrypted, even from a backup),
   `ALLOW_FAKE_LLM=false`, a strong `POSTGRES_PASSWORD`.
2. HTTPS in front of nginx (enable HSTS), `CORS_ORIGINS`/`PUBLIC_ORIGINS` set to real domains.
3. `METRICS_TOKEN` set if port 8000 is reachable; scrape `/metrics`, alert on `/health` ≠ ok.
4. `BACKUP_PATH` on a separate disk, copied off-site; run `verify.sh` after setup and monthly.
5. Turn on two-factor login for org admins; set org budgets and retention.

### Accounts and passwords

- **My account** (avatar menu): change your name, email (needs your current password), password and two-factor login.
- **Team & roles** (organization admin): reset a member's password (temporary password, shown once) or two-factor login, change roles.
- **All users** (super admin): edit anyone's name or email, reset their password, block or unblock them.
- **Forgot password?** on the login page explains the above; emailed reset links need email sending, which is not set up yet.

## Voice calls (Gemini Live)

Visitors can tap the microphone in the widget (or the `/c/` page) and talk to the bot in real time;
editors can try it from **Playground → Voice call** on the draft. Turn it on per bot in **Bot builder → Voice calls**
(model, voice, call length 1–15 min, Gemini key secret), then publish.

- Path: browser ↔ `wss://…/api/v1/bots/{slug}/voice` (playground: `/api/admin/bots/{id}/playground/voice`) ↔ Gemini Live.
  The widget key and session token (or the admin token) go in the first message, never in the URL.
- The bot uses the same knowledge, lists and actions as chat. A booking is saved only when the **server** hears
  "yes / haan" in the caller's transcript or the caller taps Confirm (`app/engine/voice.py`).
- Transcripts are stored as normal messages (marked `voice`), so Conversations, Analytics and the token budget include calls.
- Needs a Gemini key (`api_key_secret` in the voice settings, else the chat key when the chat model is Gemini, else
  `GEMINI_API_KEY`). The offline model (`fake`) has a voice stand-in used by `tests/test_voice.py`.
- Phone call options (same section): **First sentence on a call** (said word for word), **Let the bot end the call
  itself** (an `end_call` tool; the line drops after the goodbye has played) and **Caller's mobile number** (ask to
  confirm the calling number, or use it without asking).
- nginx forwards the WebSocket upgrade for the two voice paths (`admin/nginx.conf`). Behind another proxy or load
  balancer, allow WebSockets with a read timeout above 15 minutes.
- Browsers allow the microphone only on `https://` pages (or `localhost`).
- Our pages send `Permissions-Policy: microphone=(self)` (camera and location stay off) and serve the mic processor as
  `/voice-worklet.js`, so the strict Content-Security-Policy needs no `blob:`. On a customer site the widget runs in the
  site's own page: if that site sends a Permissions-Policy, it must allow `microphone`; an iframe of `/c/…` needs
  `allow="microphone"`.

## Phone calls (Twilio)

People can phone a Twilio number and talk to the bot (same Gemini Live voice, knowledge, forms and actions).
Set it up in **Channels → Phone calls (Twilio)** (org admin): the number in +E.164 form, the Account SID, and the
Auth Token stored as an `api_token` secret. In Twilio Console → Phone Numbers → your number → Voice configuration,
set **A call comes in** to `https://<public address>/api/v1/webhooks/twilio/voice` (HTTP POST). Publish the bot.

- Flow: Twilio webhook (signature-checked with the auth token) → TwiML `<Connect><Stream>` with a 2-minute call token as
  a `<Parameter>` → WebSocket `/api/v1/twilio/stream` → `VoiceSession` (`app/api/public/twilio.py`, `app/channels/twilio.py`).
  8 kHz mu-law is converted to/from 16/24 kHz PCM in pure Python.
- Confirming a booking: the caller says "yes" / "haan" (checked by the server) or presses **1** (2 cancels).
- The caller's number is offered as their mobile number ("the number you are calling from, ending 3210?").
- After a booking the caller gets an SMS with the reference number from the same Twilio number (switch on the card).
- Twilio must reach the server over https/wss. Locally: `ngrok http 8080` and use the ngrok address. nginx keeps the
  tunnel's `X-Forwarded-Proto`, because Twilio signs the exact https URL; or set `PUBLIC_BASE_URL`.
- Twilio trial accounts only call verified numbers and play a trial notice first. An Indian (+91) Twilio number needs
  business documents; a US number works for testing, but callers in India pay international rates.


### Plivo instead of Twilio

The same card has a **Phone provider** switch. Choose **Plivo**, then enter the Plivo number in +E.164 form, the
**Auth ID** and the Auth Token (an `api_token` secret). In Plivo Console → Voice → Applications, create an XML application
with Answer URL `https://<public address>/api/v1/webhooks/plivo/voice` (POST), and attach it to the number
(Phone Numbers → number → Application Type: XML Application).

- Flow: Answer URL (checked with `X-Plivo-Signature-V3` + nonce, HMAC-SHA256 with the auth token) → Plivo XML
  `<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">` → WebSocket
  `/api/v1/plivo/stream?t=<2-minute call token>` → the same relay as Twilio (`app/api/public/plivo.py`, `app/channels/plivo.py`).
- Audio out is sent as `playAudio`; barge-in sends `clearAudio`; keypad 1/2 arrive as `dtmf` events.
- Booking SMS uses Plivo's Message API. Indian numbers need DLT registration for SMS and KYC for the phone number.
- Tests: `tests/test_plivo.py` (simulated Plivo, FakeLive model).


### Smartping (VoiceStreaming)

Choose **Smartping** on the phone card and enter your Smartping DID (+E.164). Smartping has no webhook: it opens our
WebSocket for every call. After Save the card shows the **WebSocket URL** to send to Smartping:
`wss://<public address>/api/v1/smartping/stream/<stream key>?bot_phone_number={{did_number}}&origination_number=...`.
The stream key (generated per channel, **Make a new key** rotates it) is the only credential, because Smartping signs
nothing; a connection with a wrong key is refused before it is accepted.

- Messages follow Twilio Media Streams: `connected`, `start` (stream id, media format, custom parameters), `media`,
  `mark`, `stop`; we send `media` in 20 ms frames (160 bytes mu-law, or 320 bytes if `start` says linear PCM), `clear`
  on barge-in, `hangupCall` when the bot ends the call, and `transfer` when the bot hands over to a person: to an InTalk
  queue or an outside number, as chosen on the card.
- **Outbound calls:** add the Smartping API host and the `x-api-token` (an `api_token` secret), then **Call a customer**
  on the card (or `POST /api/admin/bots/{id}/channels/phone/call` with `phone_number`, optional `name` and `purpose`).
  Smartping rings the customer and opens the same WebSocket; the bot greets them by name and says why it called.
- No booking SMS (Smartping's voice API has none); keypad confirmation is not in their spec, so callers say "yes".
- Code: `app/api/public/smartping.py`, `app/channels/smartping.py`; tests `tests/test_smartping.py`.

## Admin menu and roles

Sign-up is one full-screen journey, one page per step: Account → Organization → Bot. It ends on **Home**, which
shows the organization, the bot's state and quick links. There is no separate setup guide (decision 91).

**My bots** lists bots as cards, each with its state and next step. **+ New bot** (`/bots/new`) is one
full-screen flow to go-live (decision 97): pick what it should do (templates in plain words), name it, add
knowledge, try it in a test chat, publish, and put it on the website (embed code), WhatsApp or a phone number.
Every step can be skipped; the full pages are for editing later. Import and
export are in the folded section at the bottom of My bots. **New organization** (`/orgs/new`) creates the
organization and adds its people in one flow.

The sidebar groups: **Home**, **Build**, **Deploy**, **Monitor** and **Organization**; super admins also see
**Platform**.
Each person sees only what their role allows:

| Role | Can |
| --- | --- |
| Viewer | Reports and the team list (read only) |
| Operator | + answer chats that need a person, see and edit records |
| Editor | + build, test and publish bots, templates, knowledge, website chat keys, outbound calls |
| Organization admin | + team members and roles, API keys, phone/WhatsApp numbers, outside data, retention, audit log |
| Super admin | Every organization, user and bot, plus the platform console |

The same table is on **Team & roles**. The menu list is `admin/src/routes/modules.ts`; the API enforces the roles.

## Sign-up and the user directory

- **Sign up** at `/signup` (linked from the landing page and the login page). Two steps: name, email and
  password; then organization name, bot name and a starting point (blank or a template). The server creates
  the user, the organization (with the user as **org admin**) and the bot in one transaction, signs them in
  and continues with the bot's steps (knowledge, test chat, publish, channel). New organizations have no AI key:
  the Knowledge and Try it steps say so and let the owner pick one once it is added under **API keys & secrets**.
  Turn sign-up off with `SIGNUP_ENABLED=false`.
- **All users** (super admins only, under **Platform** in the sidebar): every account with its organizations,
  role, number of bots, join date, whether they signed up themselves, last login, 2FA, and recent activity.
  A super admin can **block** a user (signs them out everywhere) and unblock them.
- API: `GET/POST /api/admin/auth/signup` (public), `GET /api/admin/users?q=&page=&size=`,
  `GET /api/admin/users/{id}`, `PATCH /api/admin/users/{id}` `{"is_active": false}` (super admin).
- A signed-in user can **create another organization** (Organizations & users page) while sign-up is open; they
  become its org admin. After login, users land on **Bots**; super admins land on **Platform → Overview**.
- A blocked user who types the right password sees "This account has been blocked"; a wrong password still gets
  the generic "Wrong email or password".

## Platform console (super admins)

Under **Platform** in the sidebar:

- **Overview**: users, organizations, bots, sign-ups (7 days), logins and failed logins (24 h), conversations
  (30 days), and the latest activity.
- **All organizations**: owner, members, bots (live), conversations, tokens this month, status. **Open** switches
  into the org; **Suspend** stops its members (403 `org_suspended`) and its bots on web chat, voice, phone and
  WhatsApp until **Resume**; **Delete** removes the org and everything in it after you type its slug (user
  accounts stay; the audit log keeps the delete).
- **All bots**: every bot with its organization, status, conversations and last use. **Pause** / **Set live**.
- **Activity log**: every audited event on the platform (sign-ups, logins, failed logins with the reason, org,
  bot, member, data and settings changes) with who, organization, target, details and IP. Filter by kind,
  time range, failures only, one user or one org; click a row for the full record. Passwords, secrets and tokens
  are never logged. Org admins see the same readable table for their own org under **Settings → Audit log**
  (the super admin shows as "Platform admin" there).
- API (super admin): `GET /api/admin/platform/stats`, `GET /api/admin/platform/orgs?q=&status=`,
  `PATCH /api/admin/platform/orgs/{id}` `{"status": "suspended"|"active"}`,
  `DELETE /api/admin/platform/orgs/{id}?confirm=<slug>`, `GET /api/admin/platform/bots?q=&status=&org_id=`,
  `PATCH /api/admin/platform/bots/{id}` `{"status": "paused"|"live"}`,
  `GET /api/admin/platform/activity?q=&category=&failed=&days=&user_id=&org_id=`.

## Landing page

`http://localhost:8080/` shows the public landing page (`landing/`: plain HTML, CSS and JS, no build
step). Its Login buttons open `/login`, the admin app. The `web` image copies `landing/` in, so rebuild
`web` after editing it, and bump the `?v=` number on the CSS/JS links in `landing/index.html` so
browsers fetch the new files. The hero is a scripted sample call drawn on a canvas (`landing/app.js`). The closing-section and login video is `landing/media/hero-mono.mp4`, made from
`samples/aivideo.mp4`: turned black and white, audio removed and a 1-second crossfade added so it loops without a jump.

## Tests

```bash
cd backend && uv run pytest -q
```

The suite drops and recreates a database (`TEST_DB_NAME`, default `supportbot_test`) using a
superuser DSN (`TEST_ADMIN_DSN`, default `postgresql://localhost/postgres`), then runs as a
non-superuser role so RLS is enforced. Cross-tenant isolation is tested at both the API and the
database level.
