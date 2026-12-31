# Decisions

Choices made where docs/SYSTEM_DESIGN.md was silent or ambiguous. Newest last.

1. **RLS bypass flag.** Policies allow `current_setting('app.bypass_rls') = 'on'` for platform work
   (super admin, login/refresh, worker). App code sets it only in those paths; RLS is the backstop
   for forgotten `org_id` filters, not the primary check. Tables use `FORCE ROW LEVEL SECURITY`
   and the app connects as a non-superuser role (superusers bypass RLS).
2. **Child tables without `org_id`** (`bot_versions`, `entity_fields`, `messages`, `sequences`) get
   policies that check that the parent row is visible (`EXISTS` on the RLS-filtered parent), so
   the §6 schema stays unchanged.
3. **Users can read their own memberships** across orgs (`user_id = app.user_id`) so the org
   switcher can list them; organizations are visible if current or a membership exists.
4. **Org selection:** `/orgs/{org_id}/...` routes take the org from the path; all other
   org-scoped routes take it from the `X-Org-Id` header.
5. **Super admins** act in any org with effective role `super_admin` (above `org_admin`) without
   a membership row.
6. **Refresh tokens** are opaque random strings stored as SHA-256 in a new `refresh_tokens`
   table (not in §6). Rotation on every refresh; re-use of a rotated token revokes all of that
   user's tokens. Password change revokes all refresh tokens.
7. **Invites without email (v1):** adding a member who has no account creates the user with a
   temporary password, returned once in the API response. Same for password reset. An email/SMS
   invite flow can replace this when a notification adapter exists.
8. **Login rate limit (5/min/IP)** is an in-process limiter. Fine for one API process; move to a
   Postgres counter (or Redis, per §3 "optional later") when the API runs multiple replicas.
9. **Emails** are validated with a permissive pattern and stored lower-case (column stays
   `citext`). Strict validators reject domains like `.local` that internal deployments use.
10. **Compose `web` + `nginx` merged** into one `web` container (nginx serving the admin build
    and proxying `/api`). §3 lists them separately; one container is simpler and equivalent.
11. **Migration 0001 creates the full §6 schema** up front (all phases), while SQLAlchemy models
    are added per phase as the code needs them.
12. **Admin UI components** are a small local set (`admin/src/components/ui.tsx`) styled with
    Tailwind instead of the shadcn/ui CLI, to keep phase 1 dependency-free; shadcn components can
    be added later without changing pages.
13. **API docs** are served at `/api/docs` so they work through the nginx `/api` route.

## Phase 2

14. **Embeddings are fixed at 768 dims** (`chunks.embedding vector(768)`). Gemini uses
    `gemini-embedding-001` with `outputDimensionality=768` (the design's `text-embedding-004` is
    the older model); OpenAI uses `text-embedding-3-small` with `dimensions=768`. Vectors are
    re-normalised because reduced-dimension embeddings are not unit length.
15. **Embedding and chunk settings are bot-level, not versioned.** Chunks belong to the bot, so
    changing the embedding model or chunk size re-indexes every source at once and both the
    draft (playground) and the published version search the same index.
16. **`rag.min_score` filters the vector leg** (cosine similarity). Keyword hits already matched
    every query term, so they pass; both lists are then fused with RRF (k = 60).
17. **Offline "fake" provider** (`provider: fake`): hashed bag-of-words embeddings and a model
    that only answers from retrieved context. Used by tests and for demos without an API key;
    `ALLOW_FAKE_LLM=false` disables it in production.
18. **Streaming:** Gemini streams token by token (SSE). OpenAI and Anthropic adapters return the
    whole reply as one chunk in v1; true streaming for them can come in phase 6 if needed.
19. **LLM keys:** a bot names an org secret (`llm.api_key_secret`, `embedding.api_key_secret`);
    if none is set, optional platform keys from env (`GEMINI_API_KEY`, …) are used.
20. **Rollback** publishes a new version whose config is copied from the chosen version and
    resets the draft to it, so history is append-only.
21. **Migration 0002:** playground conversations have `bot_version_id = NULL` (they run on the
    draft); `knowledge_sources.config` holds Q&A pairs.
22. **URL ingestion guard:** http(s) only, every resolved address must be public, redirects are
    re-checked, 5 MB cap. Known gap: DNS rebinding between the check and the fetch; acceptable
    for admin-entered URLs in v1.
23. **LLM timeout** (30 s) is enforced per read with a deadline, and the single retry happens only
    if nothing has been streamed to the user yet.
24. **History:** the last 12 messages go to the model. Summarising older messages into
    `state.summary` (the prompt builder already reads it) is deferred to the worker's
    `summarise` job in a later phase.
25. **Default chat model** `gemini-2.5-flash`; the model name is free text per bot, so newer
    Gemini models can be used without a code change.
26. **Uploaded files** are stored as `/data/uploads/{org}/{source}/source.{ext}`; the client's
    filename is only used as the default title.
27. **Entities are live, schemas are snapshotted.** The published snapshot copies entity schemas
    and actions; records are always the live tables. Editing a schema or action marks the bot as
    having unpublished changes; the playground always uses the current schema.
28. **Validators are built per call** from the entity dict (no cached Pydantic models): cheap,
    and admin edits take effect immediately without cache invalidation.
29. **Field key and type are fixed after creation.** Changing a type would invalidate stored
    JSONB values; delete and re-add instead. Deleting a field keeps old values in old records.
30. **References** store the referenced record id; input may be an id, an exact (case-insensitive)
    match on `match_on` / the display field / any text field (e.g. a code), or a unique partial
    match on the display field.
31. **Dry-run pre-check before confirmation.** Rules, capacity and duplicate checks run (and roll
    back) before the user is asked to confirm, so "slot full" is said before, not after, Confirm.
    The same checks run again inside the executing transaction.
32. **One savepoint per action run.** Every write of a run (sequence, insert, outbox job) is in one
    savepoint; any failed step rolls all of it back. The capacity advisory lock key is
    `bot:entity:{resolved count_where}`, held until the request's transaction commits.
33. **Token counters** are scoped `"{action}:{rendered scope}"` (plus the date for daily/monthly
    resets). Random codes use an unambiguous alphabet (no 0/O/1/I).
34. **Confirmation is handled before the LLM runs.** A Confirm payload or a yes-intent reply
    executes the stored `pending_action` directly; the result reaches the model as a server note
    in the system prompt (not a synthetic tool call, which some providers reject without
    signatures). If the reply misses the token, the success message is appended.
35. **Lookups need two factors:** the token and the entity's verifier field (first phone, else
    email). No auto `cancel_<entity>` tool: cancelling needs an explicit `update_record_status`
    action, so the admin chooses the allowed statuses.
36. **Action configs are edited as JSON** with server-side semantic checks (every field a step
    names must exist). A visual step editor can come later.
37. **Templates were pulled forward from phase 5** (endpoint + CLI) because the hospital template
    is the phase 3 acceptance fixture. Only the hospital template exists so far.
38. **File fields store a URL string** in v1; uploads for records come with the widget (phase 4).
39. **Records `status`/`ref_code` mirror the entity's `status` field and first token field**, so
    the generic columns stay indexed and filterable for any domain.

## Phase 4

40. **Chat session tokens are stateless JWTs** (`st_` + HS256, `type=chat`, conversation + bot,
    24 h). No session table; the conversation row is the session. A token for one bot is refused by another.
41. **Origin check uses `Origin`, falling back to `Referer`**; a public key with no matching
    website gets 403. `PUBLIC_ORIGINS` (the platform's own full-page chat host) is always allowed.
    Server keys skip the check and can only be created by org admins.
42. **CORS preflight is answered for any origin** by a small middleware on `/api/v1`; the real
    decision is made per request against the key, so one middleware serves every tenant's websites.
43. **Widget look settings are live, not versioned** (`bots.widget`): colour or title changes
    should not need a publish. Persona, prompt, knowledge and actions stay in the published snapshot.
44. **Buttons and token cards are stored in `messages.meta`** so history resume renders the same
    chat; buttons are only returned on the last message while its pending action is still live.
45. **Published snapshots are cached in-process (LRU by version id)**; versions are immutable, so
    no invalidation is needed.
46. **The language toggle is a hint, not a lock** (`state.lang_pref`), applied to the reply and to
    server-written texts (summaries, buttons); without it the language is detected per message.
47. **Visitor identity is a random id in localStorage** (`sb.visitor.<slug>`), upserted as a
    contact; a returning visitor within 24 h resumes the same conversation.
48. **Token card lines are built on the server** (field labels, field order, token fields left
    out), because jsonb does not keep key order and the widget should not know about entities.
49. **File uploads from the widget are deferred** (decision 38 expected them in phase 4): no
    template needs them yet, and they need malware/size handling that belongs with phase 6 hardening.


## Phase 5

50. **SMS is console-only for now** (`SMS_PROVIDER=console`, `app/channels/sms.py`): codes and
    notifications go to the worker log. A real provider plugs in behind the same `send_sms` call.
51. **Data sources support PostgreSQL and REST GET only**; MySQL/SQL Server need extra drivers and
    no template needs them yet.
52. **OCR goes through the LLM adapter** (`transcribe`, Gemini inline data) instead of Tesseract:
    no new system dependency, and one model reads both English and Hindi. Bots without a Gemini model get
    a clear "use a Gemini model for OCR" error on scanned files.
53. **Human handoff is bot config (`handoff.enabled`), not an action row**: it has no entity or
    steps, and the engine owns what happens (mode, notification, outcome).
54. **Live updates use Postgres LISTEN/NOTIFY + SSE**, not Redis or WebSockets (minimal deps).
    Payloads carry ids only; clients fetch details through the normal, permission-checked API.
    Streams are short (50 s) so proxies and dead connections never pile up.
55. **Outbound webhooks are deferred** (built in phase 6, decision 67): SMS covers the template need; generic webhooks need
    signing, retries and a delivery log that fit better with phase 6 hardening.
56. **Export format = template format** (`supportbot.bot/v1`), so an exported bot can be dropped
    into `app/templates/` as a new pack. Secret names, bookings and personal fields are never exported.
57. **"Unanswered" is a heuristic**: the bot has knowledge, a model was available, retrieval found
    nothing, no tool was used, and the question had at least 3 words. Thumbs-down replies join the
    same review list.
58. **Outcome rules**: booked if the bot wrote a record; handoff is sticky; otherwise resolved.
59. **An operator must take over before replying** (org admins may reply to any human-mode chat),
    so two people never answer the same visitor without knowing.
60. **Data source writes are org-admin only** (they hold credentials to outside systems); editors
    can read and use them in actions. Queries are read-only by construction: static SELECT check
    plus a READ ONLY transaction.

## Phase 6

61. **Metrics and TOTP are hand-rolled** (`app/metrics.py`, `app/services/totp.py`, ~100 lines each)
    instead of adding prometheus_client and pyotp: both are small, well-specified formats (Prometheus
    text, RFC 6238), keeping dependencies minimal.
62. **Token budget is set by super admins only and counts chat tokens only**; embeddings are cheap and
    happen at upload time. Usage is per UTC calendar month. Over budget the bot still answers with its
    fallback message (no error shown to visitors) and the block is counted.
63. **Retention keeps records and human-mode chats**: bookings are business data with their own life;
    a chat a person is handling right now is never deleted. Records lose the link to the deleted
    conversation/contact; contacts with nothing left are deleted. Runs nightly at
    `RETENTION_HOUR_UTC` under an advisory lock so two workers never run it twice.
64. **Backups are made as the postgres superuser**: forced RLS hides every row from the table owner,
    so the app role cannot dump. Backups stay local (user's choice); `verify.sh` restores into a
    scratch database to prove a dump is usable.
65. **SQL checks = regex pre-check + sqlglot parse + READ ONLY transaction** (one new dependency,
    pure Python): the parse catches what regexes miss (data-modifying CTEs, `SELECT INTO`, banned
    functions inside expressions).
66. **2FA is optional per user** (user's choice); org admins and super admins can reset it. Codes are
    single-use (last step stored), ±1 step clock drift allowed.
67. **Webhook signature covers the timestamp** (`HMAC(secret, "<ts>.<body>")`) so a captured request
    cannot be replayed later; receivers should reject old timestamps. Deliveries are rows (log + resend)
    and jobs (retry with backoff); the URL passes the same SSRF check as URL knowledge sources.
68. **PII is masked wherever it is stored for display rather than business use**: logs, the
    playground trace, stored tool arguments, analytics question lists. Records keep real values
    (they are the business data) and are protected by roles and RLS.
69. **Load test uses the offline model**: it measures the platform (queueing, DB, streaming) without
    spending Gemini quota; Gemini latency is outside our control and shows in the metrics in production.
70. **Guided, JSON-free admin for entities and actions** (2026-12-09): the screens are renamed
    *Lists & forms* and *Bot actions* (API and table names unchanged). New lists/forms start from a
    wizard (list vs form, starter fields, links); fields use plain kinds, suggested bot questions and
    preset rules. Booking actions are edited as tickable blocks that generate the same `ActionConfig`;
    `admin/src/lib/actionModel.ts` parses a config back into blocks and falls back to the JSON editor
    whenever a config uses anything the blocks can't show, so no setting is lost. All template
    booking actions round-trip unchanged. External queries stay JSON (they are SQL/REST by nature).
71. **`check_rule` weekday_allowed takes fixed `days`** as well as `source`: "open Mon to Sat" is the
    commonest rule and shouldn't need a list with a working-days field.
72. **Voice calls use Gemini Live through our server** (2026-12-09; voice was a v1 non-goal and §11 suggested
    Deepgram → engine → ElevenLabs). Gemini's native-audio Live API gives sub-second replies, barge-in and Hindi/
    English in one model, with no extra vendors. The browser never talks to Gemini directly: our WebSocket relays
    audio so the server keeps the system prompt, the key, the tools and the confirmation protocol. Writes still go
    only through `_confirmation_step`, triggered by the server's own check of the transcript ("yes"/"haan", short
    utterance, no "no") or a tap, never by the model. WebSockets are used for voice only (decision 54 stands for
    chat). Per-bot settings: enabled (off by default), model (default `gemini-4-live`), voice, max minutes (default 5).
73. **Microphone allowed on our own pages only** (2026-12-09): phase 6's `Permissions-Policy: microphone=()` silently
    blocked voice calls. It is now `microphone=(self)`; camera and geolocation stay disabled. The AudioWorklet is a
    served file (`/voice-worklet.js`, CORS-open for widgets on customer sites) instead of a `blob:` URL, so the CSP keeps
    `script-src 'self'`. An inline copy remains as a fallback for host pages without a strict CSP.
74. **Phone calls through Twilio Media Streams** (2026-12-09). A `phone` channel (one Twilio number per bot, unique
    across orgs) reuses `VoiceSession`, so phone calls get the same tools, server-checked "yes", transcripts and token
    budget as the widget. The webhook is checked with Twilio's HMAC-SHA1 signature; the stream WebSocket is authorised
    by a 2-minute JWT passed as a TwiML `<Parameter>` (not in the URL). On a phone there is no Confirm button, so
    keypad **1** confirms and **2** cancels (DTMF). The caller's number is put in the voice rules so the bot can offer it
    as the mobile number (asked aloud, never used silently). After a booking the reference number is sent by SMS from
    the same number (per-channel switch, on by default). Audio is converted in pure Python (audioop is removed in 3.13).
    Each call is its own conversation (`channel = "phone"`, contact = caller number, `state.call_sid`).
75. **Status lookups know what a reference looks like** (2026-12-09). A lookup/cancel tool now tells the model the
    reference format, taken from the entity's `generate_token` step (e.g. "looks like ADM-2026-00001"), and that both the
    reference and the verifier are needed. The server returns `need_reference` (instead of searching) when the reference
    is empty, equals the mobile number, or does not fit that format, so the model asks the user for it. Found when the
    bot put a parent's phone number in `ref_code` and answered "not found".

76. **Self-service sign-up and a platform user directory** (2026-12-18; design §5 had orgs created by a super admin
    only). `POST /api/admin/auth/signup` creates user + organization (creator = org_admin) + first bot (blank or a
    template pack, with sample data) in one transaction; the bot is written after switching the transaction to the new
    org's RLS context. Org slug comes from the name, with a random suffix when taken. Abuse limits: per-IP hourly limit
    (in-process, like login) and `SIGNUP_ENABLED`; no email verification yet (no mail provider in v1). New orgs get no
    LLM key or token budget of their own beyond the platform defaults. Super admins get `/api/admin/users` (list,
    search by name/email/org, detail with the last 25 audit rows, block/unblock); "last login" and "signed up
    themselves" are read from the audit log, so no schema change was needed. Super admins cannot be blocked there.

77. **Platform console and self-service orgs (2026-12-18).** Super admins get `/api/admin/platform/*`: stats, all
    orgs (suspend/resume/delete), all bots (pause/live) and a platform-wide activity log built on `audit_logs`
    (names for actor, org and target are resolved at read time; no new log table). Org suspension is a column
    (`organizations.status`, migration 0007) rather than a settings key, so org admins cannot undo it through
    `PATCH /orgs`; it is enforced in `resolve_org_context` (members get 403 `org_suspended`, super admins still
    get in) and at every public entry point (widget/voice key check, Twilio, WhatsApp). Deleting an org needs its
    slug typed back; the delete is logged and `audit_logs` has no FK, so the history survives. While sign-up is
    open, any signed-in user may `POST /orgs` and becomes its org_admin (it is no more than signing up again);
    with `SIGNUP_ENABLED=false` only super admins can. Failed logins record a reason (unknown email, wrong
    password, account blocked); a blocked user with the right password gets 403 `account_blocked`. Sign-up also
    writes `org.create`. Org admins' audit log shows the super admin as "Platform admin", not their email.

78. **Plivo as a second phone provider** (2026-12-22). The `phone` channel gets `config.provider` (`twilio` default, or
    `plivo`); one number per bot either way, still unique across orgs. Plivo uses its own Audio Streaming (bidirectional
    `<Stream>` WebSocket, 8 kHz mu-law) rather than SIP trunking to LiveKit, so calls run through the same `VoiceSession`
    relay as Twilio (`relay_call` with a small per-provider `Wire` for framing) and no second voice runtime is needed.
    The Answer URL is checked with the V3 signature (HMAC-SHA256 of URL + sorted POST params + "." + nonce). Plivo's
    `extraHeaders` only take letters and digits, so the 2-minute call token goes in the stream URL query; a stream without
    a valid token is refused before accept. A webhook answers only numbers of its own provider.

79. **GeoTechnoSoft careers template** (2026-12-22). A company-specific pack (`geotechnosoft_careers.json`) built from
    geotechnosoft.com. The role is a reference to `job_opening` (required); a "General application" opening catches
    roles that are not listed, with the wanted role in `preferred_role`. Career history is one long-text field (one line
    per previous job) rather than a child entity, because an action inserts one record. CTC fields are PII and optional;
    `hr_notes` is hidden from the bot. Phones accept Indian 10-digit or international numbers (overseas offices).

80. **Knowledge is checked live, not frozen in the version** (2026-12-22). `snapshot.has_knowledge` was set at publish
    time, so a bot published while its sources were still loading (e.g. right after creating it from a template) never
    searched them. Knowledge chunks were already live data, so chat turns and voice sessions now ask
    `bots.has_ready_knowledge` each time and add `search_knowledge` when a source is ready. Removing every source
    turns search off again without a publish.

81. **Smartping as a third phone provider** (2026-12-23). Smartping's VoiceStreaming connects straight to our WebSocket
    (no answer webhook, no signature), so each Smartping channel gets a random `stream_key` that goes in the URL **path**
    (`/api/v1/smartping/stream/{key}`; Smartping appends its own query string, and a key in the query could collide).
    The key is shown to editors like WhatsApp's verify token and can be rotated. Calls reuse the shared relay; the
    `Wire` grew `codec` (their guide says mu-law but its sample looks like PCM16, so `start.mediaFormat` decides),
    multi-message audio (exact 20 ms frames) and `finish` (hangupCall, or transfer on hand-off). Outbound calls go through
    their call-customer API; our own `customer_number`, name and purpose ride in `custom_parameters` so the bot knows who
    it called and why. The audit log masks the number called.

82. **Admin menu follows the build order; roles decide what shows** (2026-12-24). The flat list of 13 modules
    confused new users, so the sidebar is grouped as Get started → Build your bot → Test & go live → Daily work →
    Organization (→ Platform for super admins), with plainer names (Team & roles, Reports, Records, Test chat).
    A new `/setup` page walks through eight steps (organization, team, model key, bot from a template, knowledge,
    test, publish, channel); each step's done/locked state is read from existing APIs, so nothing new is stored.
    Menu items and the "What each role can do" table come from one list in `admin/src/routes/modules.ts`; the
    server's `require(...)` checks stay the real gate. After sign-in, builders land on Get started until a bot is
    live, operators on Conversations, viewers on Reports, super admins on the platform overview.
83. **Setup is one full-screen page per step, sign-up included** (2026-12-24). Following Vapi and LiveKit Cloud,
    the first run is a single journey of eight pages: Account → Organization → Bot (these three are sign-up,
    still one `/auth/signup` call at the end) → AI model → Knowledge → Team → Publish → Go live. Each page asks
    one thing, with Back and, where optional, Skip; a step rail on the left shows what is done. `/setup` renders
    outside the dashboard layout, opens on the first unfinished step and replaces the checklist page from
    decision 82. Done-state still comes from existing APIs; nothing new is stored.
84. **One "My bots" page; templates are chosen inside "New bot"** (2026-12-24). Bots and Templates were two pages
    showing internal names (`job_opening`, `book_appointment`), so users could not tell where to start. Now
    **My bots** shows each bot as a card with its state (Draft / Live vN / Paused) and the one next step, plus
    shortcuts (Edit, Knowledge, Test chat, Channels, Conversations). **+ New bot** opens a full-screen, three-page
    flow: what it should do (template cards in plain words: actions become "✓ Book appointment", entities
    become "Comes with lists of departments, doctors"; token formats are hidden) → name and model key → ready,
    with the next steps in order. The same picker is used in sign-up and Get started. Import/export moved
    into a folded section of My bots; `/templates` redirects to `/bots/new`. `GET /auth/signup` now also returns
    each template's entities and actions so sign-up can show the same cards.
85. **Every phone media stream goes through the WebSocket location in nginx** (2026-12-24). The upgrade rule
    listed Twilio's stream path only, so Plivo and Smartping streams were answered by the plain `/api/` proxy
    and failed. The regex now names all three; any new provider's stream path must be added there too.
86. **Phone call settings: opening line, the bot may hang up, caller number without asking** (2026-12-25).
    Three optional `voice` settings, set per bot in **Bot builder → Voice calls**: `greeting` (the exact first
    sentence on a call; empty = a short greeting, as before), `end_call` (adds an `end_call` tool on voice calls
    only; after the goodbye turn the server ends the session with reason `completed`, and the phone relay waits
    until the goodbye has played, measured from the audio sent, 1.5–15 s, before dropping the line) and
    `caller_number` (`confirm` = ask "Shall I use the number you are calling from?", as before; `use` = fill the
    mobile number from the calling number without asking). Defaults keep existing bots unchanged.
    The server refuses `end_call` while a summary is waiting for the caller's yes, and the voice rules say: save only
    with every detail (no placeholders), call the tool again when the caller adds detail, never say goodbye on an
    unconfirmed summary. Found on a real call: the bot saved "Pending query", got the query later and hung up unsaved.
87. **Console look for the admin, after Plivo's console** (2026-12-25). Left menu: logo with a collapse button
    (icons only, remembered in `sb.nav`), a bot switcher card at the top (current bot, its state, + New bot), then
    groups with small mono labels: Build, Deploy, Monitor, Organization, Platform; each item has an icon
    (`components/Icon.tsx`). Top bar: organization switcher dropdown (count, role under each name, check on the
    current one, "Create new organization"), the user's role as a badge, a Setup guide button and an avatar menu
    (My account, Sign out). New **Home** page (`/overview`, every role): organization ID and bot address to copy,
    tokens this month, bot state, a dismissible phone-calls banner, last-30-day figures and a /get-started card with
    Build / Deploy / Monitor tiles chosen by role. After sign-in, everyone with an organization lands on Home
    (editors without a bot still go to Get started). Styles: the indigo scale is remapped to one blue in
    `index.css` so every screen matches; cards, tables and buttons got the same mono labels, borders and radius.
88. **Foreign keys between rows a bot owns are checked at commit** (2026-12-25). Deleting a bot from the hospital
    template failed: a cascade removed its entities while a reference field (doctor -> department) still pointed
    at one, and Postgres checked that reference mid-cascade. Migration 0008 makes four such keys DEFERRABLE
    INITIALLY DEFERRED (entity_fields.ref_entity_id, actions.entity_id, data_sources.secret_id,
    conversations.contact_id), so a bot or organization delete succeeds once the whole tree is gone, and a direct
    delete of a row still in use still fails. Test: test_platform.py::test_delete_bot_with_reference_fields.
89. **A new organization and its people in one full-screen flow** (2026-12-25). Creating an organization lived in
    two places (Team & roles, All organizations) and people were added on yet another card. Now every entry (the
    top-bar "Create new organization", **+ New organization** on All organizations and on Team & roles) opens
    `/orgs/new`: Organization (name, short name filled in from it) → People (email, name, role cards; the
    temporary password is shown once per new person; for a super admin the first role offered is Organization
    admin, since the organization starts empty) → Ready (summary, "Create its first bot", "Add more people").
    The inline create form was removed.
90. **Users edit their own details; super admins edit anyone and reset passwords; "Forgot password?" explains the
    admin reset** (2026-12-25). `PATCH /auth/me` changes your own name, or your email (needs your current password,
    must be unused; audited `auth.profile_changed`); shown as **Your details** on My account. Super admins: `PATCH
    /users/{id}` also takes `full_name` and `email` (audited `user.update`), and `POST /users/{id}/reset-password`
    gives a temporary password shown once and signs the user out everywhere (not for super admins); both on
    **All users → Details**. The login page's **Forgot password?** says who can reset it (organization admin in
    Team & roles, or the platform administrator in All users): there is no email sending yet, so no reset link.
91. **No Get started page or setup guide** (2026-12-25). The `/setup` journey, its menu item, the sidebar "Help & setup
    guide" box and the header "Setup guide" button are removed (code deleted, not hidden). After sign-up people land on
    Home; with no organization they go to New organization (`/orgs/new`); an editor with no bot goes to New bot.
    Old `/setup` links fall through to Home. Each page (My bots, Knowledge, Channels…) is reached from the menu.
93. **Admin uses the landing page's colours and type** (2026-12-25). Replaces the Render look: deep green #0b3327
    for main buttons and dark panels (hover #1d5a48), marigold #f7b32b as the accent (current step, focus ring,
    chart bars), pale green #e6f2ec for highlights and selected items, green-greys for text and lines (ink #0e211a,
    grey #52645c, line #cfdad4), Helvetica Neue, 6px corners, all from `landing/styles.css`. Done by remapping the
    Tailwind indigo, slate and green scales in `admin/src/index.css`, so every screen follows.
94. **One `deploy.sh` for install and updates** (2026-12-25). Docker Compose stays the runtime. First run writes
    `.env` with random secrets and production settings; `--domain` adds Caddy (generated `docker/caddy/`, not
    committed) for HTTPS, which phone providers need, and keeps the app port on localhost. Each later run pulls,
    dumps the database to `backups/`, rebuilds, waits for a healthy API and checks `/health`; `.env` is never
    overwritten.
95. **Smartping caller audio is the first media track** (2026-12-28). Outbound test calls connected and the bot spoke,
    but it never heard the customer: only `track: "inbound"` audio was used, and Smartping's guide allows "inbound" or
    "outbound". The stream now locks onto the first track that arrives (the customer's line streams from connect) and
    ignores a later second track, so the bot cannot hear its own echo. Outbound calls also skip the fixed inbound
    greeting and follow the outbound rules. Each Smartping call logs its tracks, events, end reason and length.
96. **GeoTechnoSoft template is the three-way call desk** (2026-12-28). The template had the old careers flow (a job
    openings table, a 22-field application, status and withdraw), while the real Geo bot runs the three-way script.
    The template now matches that script: customer query (name, email, query), new-project lead (service, name,
    email) and job seeker. The job openings table, its 12 sample jobs and the status/withdraw/enquiry lookups are
    gone; a job seeker leaves only a mobile number (on a call, the caller's number, no confirmation step) and is sent
    to the careers page or HR email. Bots already made from the old template are not changed.
97. **New bot is one guided flow to go-live** (2026-12-29). The last page of New bot was a list of links ("Add
    knowledge", "Open test chat", "Open Channels") that dropped people into the full pages. The flow now has six
    steps: What it does, Name it, Add knowledge, Try it, Publish, Go live. Each one does its work on its own page
    (add sources, a plain test chat, publish, website key and embed code or the WhatsApp/phone form); the full pages
    stay for editing later. Sign-up continues into the same steps (`/bots/new?bot=<id>` resumes at Add knowledge).
    Sign-up never asks for an AI key, so the Knowledge and Try it steps offer a saved key, or point to API keys &
    secrets. Choosing or changing a bot's key re-queues its failed knowledge sources (they failed for lack of a key);
    sources that are ready are not read again.
98. **GeoTechnoSoft calls end as soon as the details are saved** (2026-12-30). Callers waited through a read-back,
    a confirm and an "anything else?" before the line dropped. The template's three actions no longer ask for a
    confirmation (the email is still spelled and repeated back once). Right after the server saves, the bot gives the
    closing line (the QRY number for an existing customer; "our team will contact you" for a new project; the careers
    page and HR@geotechnosoft.com for a job seeker), says goodbye and calls `end_call` in the same turn. Bots already
    made from the older template keep their own copy: update them in the Bot builder or create the bot again.
99. **A silent or off-topic caller gets two tries, then the call ends** (2026-12-30). Callers who said nothing kept the
    line open until max_minutes. New `voice.silence_seconds` (5-60, empty = wait as before; works only with
    `end_call`): when the caller says nothing that long after the bot's audio has finished playing, the server tells
    the bot to ask again; a second silence in a row makes it say goodbye, and the call ends after that turn. Anything
    the caller says resets the count. The check runs in `run_timer`, so web voice, Twilio, Plivo and Smartping all get it.
    The GeoTechnoSoft template sets 8 seconds, and its script asks for each detail at most twice: after a second
    unrelated or missing answer the bot says a short goodbye and hangs up.
100. **The inbox is one thread per person** (2026-12-31). Each call or chat was its own row, so one caller filled the
    list. Now a person is the last 10 digits of their phone number (the same number on phone and WhatsApp, any bot, is
    one person), else their contact (a returning website visitor), else the single conversation. The list shows one row
    per person: their latest conversation that matches the filters, with totals over all their conversations.
    `GET /conversations/{id}/thread` returns that conversation plus the person's earlier ones (last 50), oldest first;
    the transcript shows them as one thread with a divider per call or chat. Take over and reply act on the latest.
    No schema change: grouping is computed in the query.
