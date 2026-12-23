# Security review — phase 6 (2026-12-08)

Scope: the whole platform as built in phases 1–6, checked against design §12. Method: code read of
every admin and public route, an automated cross-tenant sweep, targeted tests, and a look at the
Docker deployment (nginx headers, exposed ports, startup checks). Not a third-party penetration test.

## Fixed in this review

| # | Finding | Severity | Fix |
|---|---|---|---|
| 1 | Failed-login audit rows were written inside the session that then raised, so they were rolled back: brute-force attempts left no trace. | Medium | `auth.login` records the failure, commits, then raises. Test `test_failed_logins_are_audited`. |
| 2 | `GET /api/admin/bots/{id}/conversations` with another org's bot id returned `200 []` instead of 404 (no data leaked thanks to RLS, but it confirmed nothing and was inconsistent). | Low | The route loads the bot through `get_bot` first → 404. Found by the API sweep. |
| 3 | External SQL queries were checked by regex only; data-modifying CTEs, `SELECT … INTO` or dangerous functions inside expressions could slip through the static check (the READ ONLY transaction still blocked writes). | Medium | sqlglot parse: exactly one SELECT/UNION tree, no DML/DDL/INTO/COPY/SET/LOCK nodes, banned function list. |
| 4 | Tool arguments (phone numbers, emails typed by visitors) were stored and shown unmasked in the playground trace and conversation transcripts' debug data. | Low | `_mask_pii_args` before storing tool args and in the trace; analytics question lists masked too. |
| 5 | Webhook signatures (phase 5 plan) had no timestamp, so a captured call could be replayed. | Low | Signature over `"<timestamp>.<body>"`, timestamp header sent. |
| 6 | No security headers on the admin/widget nginx; server version shown. | Low | CSP, `X-Frame-Options: DENY` (except the embeddable `/c/` chat), nosniff, Referrer-Policy, Permissions-Policy, `server_tokens off`. HSTS ready to enable behind HTTPS. |
| 7 | The app would start in production with the default `JWT_SECRET`, no `APP_MASTER_KEY`, or the fake model enabled. | Medium | `APP_ENV=production` refuses to start and lists the problems. |
| 8 | No second factor for admin accounts. | Medium | Optional TOTP per user, single-use codes, admin reset (audited). |

## Checked and holding

- **Tenant isolation.** Every tenant table has `org_id` with RLS `FORCE`d; the app connects as a
  non-superuser. `test_no_cross_tenant_leaks_database` asserts forced RLS on every non-platform table
  and that org B can neither read nor write org A's rows. `test_no_cross_tenant_leaks_api` calls all
  74 parameterised admin route/method pairs with org A's ids as org B: every one returns
  403/404/405/409/422, list endpoints show none of A's ids, A's data is unchanged.
- **Auth.** argon2 hashes; JWT access 15 min, refresh 7 days with rotation and reuse detection;
  login rate limit per IP; role checks via `require()` on every admin route.
- **Secrets.** Fernet at rest, write-only in the API, never in exports; API keys stored as SHA-256
  and shown once; widget keys limited to allowed origins.
- **Server owns writes.** The model proposes; the server validates against entity fields, checks
  permissions and writes only after confirmation; token numbers via advisory lock in the same
  transaction.
- **SSRF.** URL knowledge sources, REST data sources and webhooks refuse private, loopback and
  link-local addresses (DNS resolved first) unless explicitly allowed for data sources.
- **Public chat.** Session tokens per conversation, per-IP session and per-conversation message
  limits, origin check, WhatsApp webhooks verified with `X-Hub-Signature-256`.
- **Logs.** JSON logs mask phone numbers and emails; the uvicorn access log (which would print query
  strings) is replaced by the request middleware's log line.
- **Exposure.** Only nginx (port 8080) is published. `/metrics` is served only on the api container (not proxied by nginx; optional
  bearer token). Postgres and the api are reachable only inside the compose network.
- **Backups.** Dumps include encrypted secrets only; `APP_MASTER_KEY` is not in the backup and must
  be stored separately. Checksums are verified before restore.

## Open items / recommendations

- Put HTTPS in front and enable HSTS; set `CORS_ORIGINS`/`PUBLIC_ORIGINS` to real domains.
- Make 2FA mandatory for org admins once users are used to it (setting not built).
- Rate limiting is in-process per api instance; with several api replicas, limit at the proxy too.
- Copy backups off the server and encrypt them at rest there.
- WhatsApp has only been tested with mocks; review again when a real number is connected.
- Refresh tokens are stored in `localStorage` by the admin SPA (XSS would expose them); the strict
  CSP mitigates this. An httpOnly cookie flow would be stronger.
