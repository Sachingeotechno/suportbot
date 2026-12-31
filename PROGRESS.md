# Progress

Phases from docs/SYSTEM_DESIGN.md §15.

| Phase | Status |
|---|---|
| 1. Foundation | Done (2026-12-08) |
| 2. Bot builder + knowledge | Done — accepted (2026-12-08) |
| 3. Entities, records, actions | Done — accepted (2026-12-08) |
| 4. Widget + public API | Done — accepted (2026-12-08) |
| 5. Operations | Done — accepted (2026-12-08) |
| 6. Hardening | Done — awaiting review (2026-12-08) |

## Phase 1 — Foundation

Delivered
- Monorepo layout per §14 (`backend/`, `admin/`, `widget/` since phase 4).
- Alembic migration `0001`: full §6 schema + `refresh_tokens` + RLS policies on every tenant table.
- Auth: login, refresh (rotation + reuse detection), logout, me, change password; argon2 hashes;
  JWT access 15 min / refresh 7 days; login rate limit 5/min/IP.
- Orgs & members API with RBAC (`require(role)`), last-admin protection, temp-password invites/resets.
- Secrets API (Fernet-encrypted, write-only values), audit log on every admin write (secret values redacted).
- Worker loop on the `jobs` table (`FOR UPDATE SKIP LOCKED`, retries with backoff).
- Admin shell: login, org switcher, sidebar of the 12 modules, Organizations & users, Secrets, Audit log.
- Docker Compose: postgres (pgvector), api, worker, web.

Acceptance ("Done when")
- [x] Super admin creates org + users — `tests/test_phase1_acceptance.py::test_super_admin_creates_org_and_users`
- [x] Editor cannot see another org's data — `test_editor_cannot_see_other_org`, `test_rls_blocks_cross_tenant_reads_and_writes_at_db_level`
- [x] `docker compose up` starts everything — verified 2026-12-08 on Colima: postgres, api (migrates, healthy), worker (processes jobs), web on :8080; app connects as a non-superuser role (RLS enforced)

Not in phase 1 (deferred by the design): TOTP 2FA (optional), audit of reads, retention job (phase 6).

## Phase 2 — Bot builder + knowledge

Delivered
- Bots API: CRUD, validated config (design §4), draft → publish snapshots, version list, rollback.
- LLM adapters (`app/llm/`): Gemini (streaming, tool calls, thought signatures, embeddings),
  OpenAI, Anthropic (chat), offline fake. Keys from org secrets or platform env defaults.
- Knowledge: upload PDF/DOCX/XLSX/CSV/TXT/MD (20 MB, magic-byte check), URLs (SSRF-guarded), Q&A
  pairs; worker `ingest_source` job: extract → clean (NFC) → chunk (~500/80 tokens, title >
  heading prefix) → embed (batches of 64, retry) → atomic replace; skip when unchanged; scanned
  PDFs fail with "needs OCR".
- Hybrid retrieval in Postgres (pgvector cosine + `simple` full-text, RRF), test-search endpoint.
- Engine: per-message loop with language detection, pre-retrieval, query rewrite for follow-ups,
  platform rules + admin prompt, `search_knowledge` tool loop (max 5), citations, fallback on
  LLM failure, persistence of messages/tool calls/tokens/latency.
- Playground over SSE with debug trace (retrieved chunks, tool calls, tokens, latency, errors).
- Admin UI: Bots list, Bot builder (all config sections, publish, versions, rollback),
  Knowledge base (drag-drop, URL, Q&A, live status, chunk preview, re-index, test search),
  Playground (streaming chat, citations, quick replies, debug panel, reset).
- Sample brochure: `samples/city-care-brochure.pdf`.

Acceptance ("Done when") — `backend/tests/test_phase2_acceptance.py`
- [x] Brochure ready in < 60 s — test, and about 3 s in Docker
- [x] "OPD timings?" answered with a citation — test, and in the Docker playground
- [x] "I don't know" for out-of-scope questions — test, and in the Docker playground
- [x] Real Gemini key — reviewed and accepted by the user in their Docker setup (2026-12-08)

Not in phase 2 (by design): entity/action tools (phase 3), handoff takeover (phase 5),
conversation summarisation (deferred, see DECISIONS 24).

## Phase 3 — Entities, records, actions

Delivered
- Migration `0003`: `records.idempotency_key` (unique per bot), record/field/action indexes.
- Schema builder API: entities and fields (14 field types, validation: regex, min/max, lengths,
  relative dates such as `today+15`, multi-select enums, references, PII, visible-to-bot), reorder.
- Dynamic validation from `entity_fields` (`app/services/fields.py`), shared by the admin API,
  imports and the bot; references resolve server-side from an id, code or name.
- Records API: CRUD, filters (`q`, `status`, `from`/`to`, `f.<field>`), CSV/XLSX import with
  auto-mapping and dry run, CSV/XLSX export (PII masked; `include_pii` = org_admin only, audited,
  formula injection neutralised).
- Actions API + test runner (dry run rolls back everything). Types: composite, create_record,
  lookup_record, update_record_status, check_availability. Steps: validate, resolve_reference,
  check_rule (weekday/date range/time window), check_capacity (advisory lock), check_duplicate,
  generate_token (atomic `sequences` upsert; `{seq:03}`, `{rand:N}`, dates, field paths; reset
  daily/monthly), insert_record, update_record, notify (webhook outbox job, HMAC-signed, SSRF-checked).
  All steps of one run share one savepoint; rate limits per field value.
- Engine: tool factory (`list_<entity>`, `create_<entity>`, `lookup_<entity>`, named actions),
  server-side executor with slot filling into `state.pending_action`, pre-check before
  confirmation, PII-masked summaries, Confirm/Edit buttons, yes/no intent, expiry (10 min)
  with re-check, idempotent execution (pending id = idempotency key, double tap replays),
  token card in the `message` event; entity catalogue + pending state in the system prompt.
- Snapshots now include entities and actions; editing either marks the bot as having unpublished changes.
- Hospital template (`backend/app/templates/hospital.json`), `POST /bots/from-template/{key}`,
  `GET /bots/templates`, CLI `python -m app.cli seed-template`.
- Admin UI: Entities (schema builder), Data browser (filters, add/edit, import, export),
  Actions (JSON config editor with server-side checks, test panel), Token rules overview,
  "Start from a template" on Bots, Playground Confirm/Edit buttons and token card.

Acceptance ("Done when") — `backend/tests/test_phase3_acceptance.py`
- [x] Full §13 sample conversation in the playground — test with a scripted model (services →
  knowledge with citation → partial booking → name/age → invalid phone → masked confirmation →
  Confirm → `OPD-YYYYMMDD-001` → double tap replay → status lookup (wrong phone = not found) →
  cancel with "haan"); also run against real Gemini (`gemini-2.5-flash`) in Docker on 2026-12-08.
- [x] 50 parallel bookings for a 20-capacity day → exactly 20 records, tokens 001–020, sequence = 20
- [x] Invalid phone is re-asked — `test_invalid_phone_is_reasked` and the conversation test
- Other tests: `tests/test_entities.py` (schema rules, validation, filters, import/export + PII,
  cross-tenant, action config checks, dry run, rate limit, tool generation, templates). 63 tests pass.

Not in phase 3 (by design): external_query / webhook / handoff actions and data sources (phase 5),
OTP verification (phase 5), public chat API and widget (phase 4).

## Phase 4 — Widget + public API

Delivered
- Migration `0004`: `bots.widget` (look settings), `messages.meta` (buttons + token card, so a
  resumed chat renders the same), `contacts`, `api_keys` (SHA-256 hash, prefix, allowed origins).
- Public API `/api/v1` (`app/api/public/chat.py`): config, sessions (contact per visitor id,
  resume within 24 h), messages (SSE or JSON; debug events never leave the server), history,
  feedback. Bot key in `X-Bot-Key`; public keys checked against the key's websites (Origin, else
  Referer); session token is a signed JWT bound to the conversation and bot.
- Limits: 20 messages/min per conversation, 10 new sessions/min per IP; payload size caps.
- EN/हिंदी toggle sets the language for the reply (`state.lang_pref`); auto-detect otherwise.
- Widget (`widget/`, vanilla TS, Shadow DOM, 17 KB / 6.6 KB gzip): launcher, panel (full screen
  under 480 px), streaming replies with typing indicator, quick replies, Confirm/Edit buttons,
  token card with Copy and Save image, citation chips, thumbs up/down, history resume, safe
  markdown (DOM only, no innerHTML of bot text), full-page mode at `/c/<slug>?k=`.
- Admin: **Channels** page (widget look with live preview, keys with allowed websites, key shown
  once, revoke, embed code, full-page link). Token card lines now use field labels in field order.
- Docker: the web image builds the widget too and serves `/widget.js` and `/c/…`.

Acceptance ("Done when") — `backend/tests/test_phase4_public.py` + manual phone check
- [x] Widget on a plain HTML page books an appointment end to end on a phone browser — checked
  on 2026-12-08 in a 375×812 mobile viewport with real Gemini: `samples/embed-demo.html` served on
  :8090 → open → "kal general medicine OPD appointment book kar do" → name/age/phone → masked
  summary → Confirm → token `OPD-20261209-003` with card; reload resumes the chat with the card.
  API flow covered by `test_public_booking_flow_resume_and_feedback`.
- [x] Wrong origin rejected — the same page on :8091 gets 403 from `/config` and shows no
  launcher; `test_config_and_origin_rules` covers allowed/other origins, the Referer fallback and revoked keys.
- Other tests: token bound to its bot, JSON mode, rate limits, language toggle, admin keys and
  widget settings (server keys are org-admin only). 69 tests pass.

Found and fixed during the phone check: the panel's `display:flex` beat the `hidden` attribute,
so on load the panel showed without starting a session (fixed with a `[hidden]` rule).

Not in phase 4 (by design): human handoff inbox (phase 5; in human mode the public API only
stores the visitor's message), file uploads in the widget (see decision 49).


## Phase 5 — Operations

Delivered
- Migration `0005`: `channels` (WhatsApp config, RLS), conversation handoff fields, message
  `unanswered`/`reviewed_at`/`author_id`/`external_id` (de-duplicates WhatsApp retries), data source
  description, indexes for the inbox and analytics.
- Live hub (`app/services/live.py`): `pg_notify` inside the transaction, one LISTEN connection per
  process, SSE to the admin inbox (`/api/admin/handoff/stream`) and to the widget
  (`/api/v1/bots/{slug}/sessions/{id}/events`); streams end after `LIVE_STREAM_SECONDS` and reconnect.
- Conversations: list/filter/search, transcript with tool calls and linked records, take over,
  reply, hand back; every channel enters through `inbound()`; bot handoff tool when
  `handoff.enabled`; outcomes booked/resolved/handoff.
- Analytics: summary, per-day series, top questions, unanswered/👎 review → Q&A pair or dismiss.
- Templates: school and govt office added (JSON only); bot export/import (`supportbot.bot/v1`).
- External data sources: PostgreSQL (static SELECT check, READ ONLY, timeout, row cap) and REST GET,
  SSRF guard, test-connection button; `external_query` action type.
- OCR via the LLM adapter (`transcribe`, Gemini inline data) for images and scanned PDFs.
- SMS notify step and OTP verification before a write (console provider).
- WhatsApp Cloud API adapter: verify + signed webhook → `whatsapp_inbound` job → same engine;
  replies as text or reply buttons; operator replies via `whatsapp_send`.
- Admin: Conversations, Analytics, Data sources, Templates (create, import, export) pages;
  external data source actions; WhatsApp card on Channels; image uploads; waiting badge.
- Widget: operator and system messages; live stream while a person handles the chat (19 KB / 7.2 KB gzip).

Acceptance ("Done when") — `backend/tests/test_phase5_acceptance.py`
- [x] An operator takes over a live chat and replies — `test_operator_takes_over_live_chat_and_replies`.
  Also checked in Docker on 2026-12-08: a widget chat on a published test bot appeared in the inbox
  without reload, *Take over* → reply in the admin, the full-page widget showed "joined the chat"
  and the operator's reply, and a second reply arrived live in the open widget.
- [x] Analytics shows bookings/day — `test_analytics_shows_bookings_per_day` (+ the Analytics page).
- [x] A bot from the school template works without code changes —
  `test_school_template_works_without_code_changes` (books a visit, gets `VIS-…`, checks status; a
  test also asserts no domain words in `app/*.py`).
- Other tests (`test_phase5.py`): govt grievance + SMS, OTP (wrong, right, lock-out), unanswered →
  Q&A, export/import round trip, PostgreSQL and REST external queries, OCR, WhatsApp (signature,
  verify, inbound → reply, buttons, duplicates, operator reply), handoff tool gating. 81 tests pass.

Found and fixed during the Docker check: the inbox crashed on *Take over* because a React effect
returned `scrollIntoView()`'s Promise (newer browsers return one) and React tried to call it as a cleanup.
The widget used to hide the bot's own reply on the turn that handed the chat to a person; it now shows
it and opens the live stream.

Not done / limits
- WhatsApp is built and tested against mocks only; no real Meta number has been connected.
- SMS is console-only (no real provider); OTP codes appear in the worker log.
- Webhook notifications to outside systems and MySQL/SQL Server data sources are not built (decisions 55, 51).
- Data written for the Docker check: test bot `asha` in City Care Hospital was published and got a
  widget key, plus one test conversation.

## Phase 6 — Hardening

Delivered
- Migration `0006`: `usage_monthly`, `webhook_deliveries` (both RLS), `worker_heartbeats`, user TOTP
  columns, indexes for housekeeping.
- Monitoring: `/health` (db, migration, queue, worker heartbeat), Prometheus `/metrics` (hand-rolled,
  optional bearer token, not proxied by nginx), JSON logs with request id and PII masking,
  `X-Request-Id` on every response, production settings check at startup.
- Cost budget per org per UTC month (super admin sets it); over budget → fallback reply, counted.
- Retention: nightly job (advisory lock, once per day) deletes old conversations, keeps records,
  prunes jobs, refresh tokens and webhook logs; audited.
- Optional per-user TOTP two-factor login (setup, enable, disable, admin reset); *My account* page.
- Outbound webhooks (deferred from phase 5): signed with timestamp, retried, delivery log + resend.
- Backups: `backup` service (pg_dump + uploads + counts + sha256, rotation), `restore.sh`, `verify.sh`.
- k6 load test (`loadtest/`), nginx security headers, `docs/SECURITY_REVIEW.md`.
- Security fixes: failed-login audit rows were rolled back (now kept); `GET /bots/{other org's bot}/conversations`
  returned an empty 200 (now 404); SQL check now also parses with sqlglot; PII masked in stored tool
  args, playground trace and analytics question lists.
- Admin: *My account* (2FA, password), login code step, *Limits* card (retention, budget, usage),
  *Reset 2FA*, webhook delivery log on *Actions*.

Acceptance ("Done when") — `backend/tests/test_phase6_acceptance.py`
- [x] p95 first-token latency < 2.5 s — `test_first_token_latency_p95_under_concurrency`
  (30 concurrent chats in-process: p95 0.28 s), and k6 in Docker on 2026-12-08: **100 virtual users
  for 2 min through nginx, 6,045 replies, 0 failed requests, server first-token p95 ≤ 0.05 s, full
  reply p95 24 ms**. Both use the offline model, so they measure the platform; real Gemini adds
  its own latency on top (visible in `supportbot_chat_first_token_seconds` in production).
- [x] No cross-tenant leaks in the test suite — `test_no_cross_tenant_leaks_database` (every tenant
  table has forced RLS; org B reads 0 rows of org A and cannot write into it) and
  `test_no_cross_tenant_leaks_api` (all 74 admin route/method pairs with org A's ids called as org B
  return 403/404/405/409/422; lists show none of A's ids; A's data unchanged).
- [x] Restore from backup verified — `test_restore_from_backup_verified` (pg_dump → pg_restore →
  counts, migration, RLS, vector search), and in Docker on 2026-12-08: `backup.sh` then `verify.sh`
  → 26 tables' counts match, migration 0006, 21 tables with forced RLS, vector search ok.
- Other tests (`test_phase6.py`): budget, retention, TOTP, failed-login audit, webhooks (signature,
  log, retry), metrics/health/logs, production settings, SQL parse cases, PII masking. 104 tests pass.

Checked in Docker on 2026-12-08: migration 0006 applied; `/health` ok with worker heartbeat; `/metrics`
answers inside the network and is not reachable through nginx; security headers present; 2FA on the
test editor: enable in *My account*, login without code → `totp_required`, wrong code → `invalid_totp`,
right code → 200, then turned off again. Found and fixed: the backup row-count query lost its first
table (a stray `SET` tag was piped into psql).

Not done / limits
- Widget file uploads stay out of scope (user's choice).
- WhatsApp still mock-tested only; SMS console-only.
- Embedding calls are not counted against the token budget (chat only).
- Backups are local; copying them off the server is up to the operator.
- Load test data: a paused `loadtest-…` bot in City Care Hospital with ~2,000 test conversations, and
  ~9.2 M (fake-model) tokens added to that org's usage for 2026-12. Retention or deleting the bot
  removes the conversations; the usage counter resets next month.

## After phase 6 — usability (2026-12-09)

- Entities and Actions screens redesigned for non-technical users: **Lists & forms** (wizard,
  plain field kinds, suggested questions, preset rules) and **Bot actions** (pick what the bot
  does, tickable rule blocks, live reference-number example, form-based *Try it*). JSON stays
  behind "Edit as JSON (advanced)" (decision 70).
- Backend: `check_rule` weekday_allowed accepts fixed `days` (decision 71); new test
  `test_wizard_form_and_fixed_open_days`. 105 tests pass; admin builds.
- Checked in the browser on City Care Hospital: created a form with the wizard, added a field,
  created a booking action, practice runs refused a closed day and booked an open day.
- `docs/SETUP_GUIDE.md` steps 5–6 and the dental example rewritten for the new screens.

## Voice calls (2026-12-09)

- Real-time voice with Gemini Live (decision 72): microphone in the widget and `/c/` page, **Voice call** in the
  Playground, **Voice calls** settings in Bot builder (off by default; model `gemini-4-live`, 5-minute calls).
- Backend: `app/llm/live.py` (Gemini Live + offline stand-in), `app/engine/voice.py` (relay, tools, server-side
  yes/tap confirmation, storage, usage, time limit), WebSocket routes, nginx upgrade. Export strips the voice key name.
- Tests: `tests/test_voice.py` (booking by spoken yes, by tap, decline, PII masking, human-mode refusal, settings).
  110 tests pass; admin and widget build (widget 26 KB).
- Checked: through nginx with the offline model; and one real Gemini Live call on Vidya: greeting audio after 1.3 s,
  answer audio 0.7 s after the question including two tool calls, answers from the school's data.
- Not yet checked: a real microphone in a browser (needs a person to speak), and a real booking by voice
  (would write into live school data).
- Fix (same day): voice was blocked by our own `Permissions-Policy: microphone=()` and the CSP blocked the
  `blob:` audio worklet; now `microphone=(self)` and a served `/voice-worklet.js` (decision 73). Clear messages for
  blocked, missing or busy microphone, non-https page and audio failure. Checked in the browser: policy allows the
  microphone and the worklet loads under the CSP.

## Phone calls via Twilio (2026-12-09)

- **Channels → Phone calls (Twilio)** card; webhook `/api/v1/webhooks/twilio/voice`, stream `/api/v1/twilio/stream`
  (decision 74). Keypad 1 confirms, caller number offered as mobile, SMS with the reference after a booking.
- Tests: `tests/test_twilio.py` (Twilio's published signature example, audio conversion, full simulated call: forged
  signature refused, TwiML, forged stream token refused, caller audio relayed, booking by keypad, SMS, outcome booked,
  hang-up). Also fixed: a booking confirmed just before hang-up now still marks the conversation booked. 113 tests pass.
- Local tunnel: `ngrok http 8080` (the address changes each time ngrok restarts on the free plan).
- Not yet checked: a real call from a phone (needs the Twilio number, its auth token secret and the webhook set).
- Fix (same day, decision 75): status checks ask for the reference number (with its format) instead of searching with
  the phone number. Replayed on Vidya: the bot now asks for the number and finds ADM-2026-00002. 114 tests pass.

## Sign-up and user directory (2026-12-18)

- Public **Sign up** page `/signup` (two steps) creates account + organization + first bot (blank or template) and opens
  the Bot builder; linked from the landing page ("Sign up", "Create your bot") and the login page (decision 76).
- Super admins: **Platform → All users** page (search, organizations with role and bot count, last login, 2FA,
  recent activity, block/unblock).
- Tests: `tests/test_signup.py` (6 tests: creation, template, duplicate email, bad input, tenant isolation, closed and
  rate-limited sign-up, user directory, blocking). Fixed `test_voice` picking a Saturday when run on a Friday (Surgery is
  closed on Saturdays). 120 tests pass; admin builds.
- Checked in the browser on localhost: full sign-up with the Hospital template (test account `signup-test@example.test`,
  org "Signup Test Clinic"), duplicate-email error, phone layout of `/signup` and the landing header.
- Not checked in the browser: the All users page (needs the super admin login); covered by API tests only.

## Platform console and flow fixes (2026-12-18)

- Super admin **Platform** section: Overview, All users, All organizations (suspend, resume, delete), All bots
  (pause, set live), Activity log (who / what / org / details / IP, filters, full record per row). Decision 77.
- Fixes from walking the flow: users land on Bots after login (was org settings); super admins land on the
  overview; blocked users are told they are blocked; signed-in users can create another organization; failed
  logins record why; sign-up logs `org.create`; org audit log shows names and plain sentences instead of raw JSON;
  the org picker marks suspended orgs and pages show a banner.
- Migration 0007 (`organizations.status`, audit-log indexes). Tests: `tests/test_platform.py` (7), updated
  `test_signup.py` and the phase 1 org-creation test. 127 tests pass; admin builds.

## Phone calls via Plivo (2026-12-22)

- [x] Phone channel has a provider switch: Twilio or Plivo (decision 78). Plivo fields: number, Auth ID, Auth Token secret.
- [x] `POST /api/v1/webhooks/plivo/voice` (V3 signature) answers with a bidirectional `<Stream>`; `/api/v1/plivo/stream`
      relays audio through the shared call relay (keypad 1/2, barge-in, transcripts, booking SMS via Plivo).
- [x] Tests: `tests/test_plivo.py` (2); full suite 129 passed. Admin builds.
- [ ] Not yet tried with a real Plivo account and number (needs the user's Plivo account; Indian numbers need KYC).

## GeoTechnoSoft careers bot (2026-12-22)

- [x] Template `geotechnosoft_careers` (decision 79): job openings, job applications with experience and career
      history, status/withdraw, business enquiries, company knowledge. Test `tests/test_template_careers.py`; full suite 130 passed.
- [x] Org **GeoTechnoSoft** (slug `geotechnosoft`) with bot **Geo - Careers & Enquiry Desk** (`careers`), published (v2),
      public widget key for the ngrok address and geotechnosoft.com. Tried with real Gemini: apply, status, enquiry, knowledge answers.
- [x] Test records APP-2026-00001 and ENQ-2026-00001 deleted (2026-12-22); the next numbers will be 00002.
- [ ] Job details (experience, salary) for roles other than Odoo Developer were not on the listing; HR should fill them in Data.
- [x] Knowledge that becomes ready after publishing is used without republishing (decision 80; test in `tests/test_template_careers.py`). Full suite 131 passed.

## Phone calls via Smartping (2026-12-23)

- [x] Smartping provider on the phone card (decision 81): stream key URL, mu-law or PCM16, 20 ms frames, barge-in clear,
      hangupCall, transfer to an InTalk queue or a number on hand-off, outbound "Call a customer". Tests
      `tests/test_smartping.py` (4); full suite 135 passed. Admin builds; deployed.
- [ ] Not yet tried with a real Smartping account: confirm the audio format, the exact query parameters and that
      `transfer` / `hangupCall` behave as documented; ask whether they can add a token or fixed IPs.


## Step-by-step setup and role-based menu (2026-12-24)

- Sidebar regrouped: Get started → Build your bot → Test & go live → Daily work → Organization (→ Platform).
  Items hidden when the role can't use them; plainer names.
- New **Get started** page (`/setup`): organization → team → AI model key → bot (template or empty) → knowledge →
  test → publish → channel, with done/locked state, inline forms for the first four and publish.
- **Team & roles**: friendly role names and a "What each role can do" table.
- Landing after sign-in depends on role. `npx tsc -b` clean; checked in the browser as an organization admin.
  Not yet click-tested as operator or viewer.

## One page per step setup (2026-12-24)

- Sign-up is three pages (account, organization, bot) and continues straight into `/setup`: AI model key,
  knowledge (web page or Q&A), team invite with role cards, publish, and website code + chat link.
- Full screen with a step rail and progress bar, Back/Skip on each page, resumes at the first unfinished step.
- Clicked through end to end in the browser with a new test sign-up (org "Wizard Test Clinic",
  wizard-test@example.test). `npx tsc -b` clean.

## My bots and New bot (2026-12-24)

- Bots + Templates merged into **My bots** (cards with state and next step) and a three-page **New bot** flow
  with plain-language template cards; same picker in sign-up and Get started. Import/export folded into My bots.
- Clicked through in the browser (created "Wizard Test OPD Desk" in the Wizard Test Clinic org). Sign-up tests
  6 passed; `npx tsc -b` clean.

## Smartping WSS through nginx (2026-12-24)

- Bug: `admin/nginx.conf` only upgraded WebSockets for `/api/v1/twilio/stream`, so Plivo and Smartping media
  streams got a 404 from nginx and never reached the API. The voice location now also matches
  `/api/v1/plivo/stream` and `/api/v1/smartping/stream/<key>`.
- GeoTechnoSoft careers bot connected to Smartping with a placeholder DID (+910000000001) until Smartping
  gives the real number. Simulated a Smartping call through ngrok: the bot streamed its greeting back
  (mu-law frames); a wrong key is refused with 403.

## GeoTechnoSoft three-way call script (2026-12-25)

- New per-bot voice settings (decision 86): opening line, `end_call` tool, use the caller's number without asking.
  Bot builder → Voice calls shows them. Tests: `tests/test_voice.py::test_voice_end_call_greeting_and_caller_number`.
- GeoTechnoSoft careers bot, published as version 3 (by a one-time script, audited "via setup script"):
  - Greeting: existing customer, new project, or job seeker.
  - Existing customer → new list **Customer query** (QRY-YYYY-NNNNN): name, email, query; phone = calling number.
  - New project → Business enquiry: Odoo ERP / Microsoft / AI / Data Science, name, email; company now optional.
  - Job seeker → careers page or resume to HR@geotechnosoft.com; nothing saved.
  - Job application, status, withdraw and enquiry-status actions turned off; job list hidden from the bot;
    human handoff off. Each path ends with a goodbye and the bot hangs up.
- Moved the careers bot's phone channel to Twilio +19153546418 (the user did this in the app); the Smartping channel was replaced.
- Fix after a real call lost a customer query (version 4): no placeholder saves, re-summarise on new detail, no hang-up on an unconfirmed summary (server guard + test).

## Console look (2026-12-25)

- Admin restyled after Plivo's console (decision 87): icon menu with mono group labels and a bot switcher,
  organization dropdown, role badge, avatar menu, new Home page (`/overview`). Checked in the browser as an
  organization admin (Home, organization dropdown, bot switcher, collapsed menu, Team & roles). Not yet checked
  as operator, viewer or super admin.
- Delete bot from My bots (trash icon on each card) and from the Bot builder's "Delete this bot" box: one dialog that lists what is removed, warns when the bot is live and needs the bot's name typed (editor and up, as the API). Checked in the browser up to the confirm step; nothing deleted.
- Bot delete fixed for bots with reference fields (decision 88, migration 0008). Deleted the two Wizard Test Clinic test bots through the new dialog; the organization and its test user remain.
- Super admins: **+ New organization** on All organizations (the top-bar "Create new organization" link lands there), then "Add its first admin" opens that org's Team & roles. Typecheck clean; not clicked through as super admin.
- New organization flow `/orgs/new` (decision 89), clicked through as an organization admin: created test org "Flow Test Clinic" with test editor flow-person@example.test. Not clicked through as super admin.
- User details and passwords (decision 90): Your details on My account, Edit details / Reset password on All users, Forgot password? help on login. Tests: `test_auth.py::test_edit_own_details_and_super_admin_edit_and_reset`. Clicked through My account (name saved and restored) and the login help; All users not clicked (needs the super admin sign-in).
- Removed Get started (/setup) and the setup guide links (decision 91); sign-up → Home, no org → New organization, no bot → New bot. Checked in the browser as org admin.
- Admin restyled with the landing page's colours and font (decision 93). Checked Home and My bots in the browser.
- `deploy.sh`: one-command server install/update with optional HTTPS (decision 94). Real fresh install tested in a separate copy (project sbtest, port 8099): database, extensions, app role, 26 tables (migration 0008) and super admin created automatically, generated login works; update run took a backup and passed; old-database guard stops a new .env. HTTPS (Caddy) checked only with `docker compose config`; not yet run on the real server.
- Smartping outbound fix (decision 95): bot now hears the customer on outbound calls; outbound greeting; per-call diagnostics log. Confirmed on a real outbound call (28/12): caller heard on track "outbound", full conversation, query QRY-2026-00001 saved. Voice rule now forbids stray words in other languages (one Japanese filler word was heard).
- GeoTechnoSoft template rewritten as the three-way call desk (decision 96): no job openings table; job seeker keeps only the mobile number. Test `test_template_careers.py` rewritten; 140 tests pass. Existing bots unchanged.
- New bot flow goes all the way to go-live (decision 97): Add knowledge → Try it → Publish → Go live as wizard steps; sign-up continues into them; AI key picker in the flow; a key change re-queues failed knowledge. Clicked through all six steps in the browser as a new sign-up (local test org Flow Two Clinic). Test added to `test_knowledge.py`.
- GeoTechnoSoft template: calls end right after the save, with no confirm step (decision 98). 141 tests pass.
- Voice: `silence_seconds` asks a silent caller once more, then ends the call; GeoTechnoSoft asks each detail at most twice (decision 99).
- Inbox: one row per person (phone number or contact) with all their calls and chats in one thread (decision 100). 144 tests pass.
