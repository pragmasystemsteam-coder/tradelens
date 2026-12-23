# Changelog

All notable changes to TradeLens. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow the increments (0.1 = Increment 1, 0.2 = Increment 2, 1.0 = Release 1 handover).

## [Unreleased]

### Fixed (Day 9, 23 Dec 2026; client demo test reports of 13-14 Dec)
- Live stream 429 on switching instrument, profile or layout: each browser tab sends a stream ID (`stream=`, a UUID
  in sessionStorage) and a reconnect from the same tab replaces its own slot (the old stream is told to stop and is
  checked again after it subscribes and at each ping); topic changes are debounced 300 ms; chart loads wait 200 ms
  while switching. The per-user cap of 6 still holds for different tabs.
- Free could pick Gold, Silver, WTI and Brent in the chart: Pro instruments are disabled there, and a Pro chart
  address shows the upgrade card without any chart, analysis or stream request. Locked Metals and Energy chips
  explain they are on Pro.
- Free setup detail repeated the Pro-only higher-timeframe numbers in its explanation: stripped by the server.
- Manual sign-out went to `/login?ended=1` ("signed in on another device"): it now closes the stream first and goes
  to `/login`; `ended=1` stays for a real eviction.
- The chart Setup tab kept the previous instrument's setup; the Methodology page said lower-timeframe confirmation
  is worth 30 (r1.0: 20, plus 10 for no opposing higher-timeframe zone); `no_conflict` showed as a raw code.
- Landing page at 375-390 px had no way to reach Features, How it works, Pricing, Methodology, Theme or Start free.
- Low: landing USD prices say "coming soon"; delete-all-drawings confirmation stays in the window and closes on a
  layout change; plain overlay labels with less overlap; "last" instead of "live" on a stale price; accessible names
  for pattern chips and setup rows; per-page titles; "More about ..." tooltips; "Free" no longer shown twice;
  "1 linked alert"; "Custom settings" badge only for user profiles (presets get a preset badge); market-closed
  banner on the scanner; dialogs for deleting alert rules, profiles and watchlists; cooldown on every alert row;
  admin timestamps without microseconds and the rules preset table no longer overflows.

### Added (Day 9)
- Ended setups: a setup ends when price reaches its opposing level before coming back to the zone
  (`target_reached`) or when it is older than 12 h (15m), 2 days (1H) or 7 days (4H) (`aged_out`). Engine
  `reevaluate(candles=...)`, deterministic and without look-ahead; migration 0006 (statuses, revision reasons,
  `setups_ended` index); the ranked list also hides overdue rows until the next close ends them.
  `GET /api/v1/setups/ended` and a "Recently ended" section on the scanner (3 days, with the reason).
- Watchlists: rename, delete (with confirmation), a message for an empty name, and 1H trend and zone status for the
  official settings (`official` in `GET /watchlists/{id}`).
- Subscription page: "Plan set by the TradeLens team · ends {date}" (or "no end date") for manual plans.
- Admin: plan column in the customer search, Activity section on the customer page (Admins), score weights as a table.

### Added (Day 8, 9 Dec 2026; tasks 3.5b, 3.7)
- Alerts (`/api/v1/alerts`): six templates, pause/resume/delete, Free 3 / Pro 20 active rules, stop while data is
  delayed, cooldown, one delivery per event per rule, in-app and e-mail (outbox) delivery, 90-day history kept after a
  rule is deleted. The close job evaluates alerts after each close; failures never stop the close.
- Notifications: `/api/v1/notifications` (paging, unread filter, mark read, mark all read), unread count in `/me`,
  `notification` SSE message on the user channel; web bell, toast and `/notifications`.
- Custom settings profiles (Pro): up to 3 profiles, immutable versions, Basic/Advanced editor, Reset to official,
  move linked alerts to a new version; profile charts and watchlists with a "Custom settings" badge; zone alerts
  pinned to a profile version. The scanner and setup alerts stay on the official settings.
- Admin: Official rules (versions, settings, weights, presets, create from active, activate with a reason; Admin only;
  audited), Data health (11 x 5 grid, gap history), Plans and offer (read-only, founder slots).
- Worker `RulesWatch`: warms a newly activated rule version (no setups or alerts from history), then switches at the
  next close. Migration 0005 `rule_activations`.
- Development only: `POST /api/v1/dev/fake-close`, `GET /api/v1/dev/outbox`. E2E-4, E2E-5 and admin operations E2E.

### Changed (Day 8)
- Notification links must be a same-site path with no backslash or control character (backend and web).
- E2E seed picks a live zone over 500 candles and flips the setup direction when none points the planned way.

### Added (Day 7, 22 Nov 2026; tasks 3.3, 3.4, 3.5a, 3.6)
- Razorpay checkout (test mode) through a `PaymentGateway` port (`integrations/razorpay`, httpx, no SDK):
  `GET /plans`, `GET /billing/subscription`, `POST /billing/checkout` (Idempotency-Key, price only from
  `plan_prices`, USD without a plan ID answers 409 `checkout_unavailable`), `/billing/change-plan` (monthly to
  annual now, annual to monthly at period end), `/billing/cancel` (period end).
- Founder offer: atomic slot claim held 30 minutes, sweeper releases it and cancels the unpaid checkout; the founder
  price renews into Pro annual; a payment after sell-out is cancelled, refunded and reported.
- `POST /webhooks/razorpay`: HMAC-SHA256 of the raw body, event identity = hash of the signed body, processed once
  under `FOR UPDATE` in a savepoint (stored error and 500 on failure), forward-only states, 3-day grace, refund
  events; `plan.changed` and cache invalidation after the commit.
- Worker billing thread: founder sweeper (1 min), expiry of trials, grace, cancelled, manual and scheduled-cancel
  plans, pending plan changes, stale checkouts (5 min), `trial_ending` mail, daily retention.
- Downgrade keeps data: alert rules get `suspended_reason` (`plan_assets`, `plan_custom`, `plan_limit`), restored
  on upgrade (new `alerts` module).
- Payments history, receipts, customer refund requests (7-day first-payment policy flag), Support records and
  Admin approves (full or partial, one Razorpay refund, lookup before paying) or rejects.
- Admin API `/api/admin/v1`: staff sign-in with a 6-digit TOTP code (Fernet-encrypted secret, single-use codes),
  8-hour admin session, Cloudflare Access JWT check (off outside production), roles Support/Admin, customers
  search and detail, manual plan change with reason, plans, refunds, audit log; `create-staff` CLI
  (development/staging only).
- Web: `/upgrade`, `/account/subscription`, `/account/payments/{id}`, refund request dialog; admin-web sign-in,
  Customers, Refunds, Activity log (Night Desk tokens). E2E-3 Upgrade and E2E-6 Admin refund.
- Dependencies: `cryptography`, `PyJWT[crypto]`, `pyotp`.

### Changed (Day 7)
- Billing repository is a package (`repository/subscriptions.py`, `repository/payments.py`).
- The API refuses to start with a Razorpay key prefix that does not match `RAZORPAY_MODE`, with Cloudflare Access
  off or misconfigured in production, or without a 32+ character `TOTP_ENCRYPTION_KEY` in production.
- Web `next.config.mjs`: `compress: false` (Next's gzip buffered the proxied SSE stream; Caddy compresses).
- Dev stack: admin app at http://localhost:3001 (`Caddyfile.dev` port 81), `ADMIN_URL`, Access off; the worker gets
  the Razorpay keys for the sweeper; `docs/DEPLOY_DEMO.md` 7a registers the webhook and lists its events.

### Added (Day 5, 15 Nov 2026)
- Worker setups and revisions with each close batch, batch-end re-evaluation, Redis scanner cache and
  `scanner.updated` (task 2.3; migration 0003 `setups.engine`).
- API foundation: DD 4.1 error body, request IDs, `__Host-` session and CSRF cookies (HMAC-stored, 7-day sliding
  idle, 2 sessions), Origin and CSRF checks, Redis rate limits, entitlements from limit keys only (cached 60 s),
  `/auth/login`, `/auth/logout`, `/me` (task 2.4).
- `/setups`, `/setups/{id}`, `/instruments`, `/prices`, `/status/data` (task 2.5); `/charts`, `/candles` with on-demand
  preset compute (thread pool, 15-minute cache, 20/min) (task 2.6); watchlists (task 2.7); SSE `/stream` (task 2.8).
- Customer web app: sign-in, scanner, chart (Lightweight Charts v5 overlays), setup panel, watchlists, methodology,
  phone layout; ESLint feature boundaries; Playwright E2E-2 via `scripts/e2e.py` (task 2.9).
- `scripts/loadcheck.py`, renamed-plan-codes gating rerun, Day 9 demo checklist `docs/demo/INCREMENT2_DEMO.md`;
  Makefile `e2e`, `loadcheck`, `test-db-renamed-plans` (task 2.10).

### Changed (Day 5)
- Request-validation errors answer 400 `validation_error` (was FastAPI's 422), per DD 4.1.
- Caddy overwrites `X-Forwarded-For` with the resolved client IP on API routes.
- The API refuses to start outside development/test without two different secrets of 32+ characters.
- `worker/main.py` builds the scorer through `analysis.scorer_for` (only analysis imports the engine).
- API database pool 10 + 30 connections with a matching worker-thread limit and an async admission gate; every
  database dependency commits before the response is sent.

### Added (Day 4, 10 Nov 2026)
- Worker candle-close pipeline (task 1.9): ingest, engine `step_batch` per instrument (highest timeframe first),
  events and state in one transaction, delayed series never stepped, restart from `series_state`, Redis
  `chart.updated` / `series.delayed` / `series.resumed`, price snapshot and throttled channel with stale flag and
  reconnect, `GET /healthz/full`.
- Golden events from two weeks of real Twelve Data EUR/USD and XAU/USD history with an independent rule review;
  `scripts/benchmark.py` (AD-03), `scripts/record_golden.py`, development-only Lightweight Charts page and
  `scripts/dev_chart.py`; engine demo checklist `docs/demo/INCREMENT1_DEMO.md` (task 1.10).
- Migration 0002: accounts, plans, prices, country currencies, founder slots, subscriptions, setups and
  append-only setup revisions, watchlists; plan loader with closed limit keys; `load-plans`, `create-user`
  (Argon2id, development/staging only) (task 2.1).
- Engine scoring: Q and C factors, combined rank from `rule_versions.weights`, counter-trend badge, batch-end
  re-evaluation and template explanations (task 2.2).

### Changed (Day 4)
- `SetupCandidate` carries the primary zone bounds, the broken level and the displacement length;
  `engine/tests/data/synthetic_2000.json` regenerated for these fields only (no rule change).
- `liquidity_levels` kinds may change while a level is active (a kind joins or a superseded one leaves).
- `seed` also loads `config/plans.json`; `normal_spread` values are flagged as placeholders (no bid/ask from
  Twelve Data).

### Added (Day 3, 8 Nov 2026)
- Engine, test-first: liquidity levels (swing, PDH/PDL, PWH/PWL, Asian/London/NY sessions), EQH/EQL with ATR
  tolerance, same-candle sweeps and breakouts; displacement; order blocks (promoted on a same-direction internal
  break within 3 candles); zone lifecycle for OBs and FVGs (touched, 50 %, filled, invalidated, retests, expiry).
- `step()` follows all ten steps of DD 3.4 and returns level changes and setup candidates; `SeriesState` v2
  with a type-checked JSON codec; `build_context`, `run_multi` (close-time merge, ties to the higher timeframe).
- Property tests on the golden file `engine/tests/data/synthetic_2000.json` (step vs run, truncation for every n,
  forming 4H candle through `run_multi`, two-process determinism); recorded-provider event test (FR-DATA-07).

### Added (Day 2, 7 Nov 2026)
- Market-data pipeline (CR-004): candle-provider port, Twelve Data adapter with FREE-plan credit limiter,
  symbol map in `config/instruments.json`, completed-candle rule, calendar-aware gaps and backfill
  (`data_gaps`, `series_status` delayed/ok), 15m/1h from 5m and 4h/1d from 1h on 17:00 New York,
  ingest job every 5 minutes in the worker, synthetic/recorded fakes for all 55 series, `verify-instruments`.
- `make test-db` (throwaway PostgreSQL), `make web-check`, GitHub Actions CI; Windows `MSYS_NO_PATHCONV`.
- Engine rules, test-first: swings, trend, BOS/CHoCH, FVG; `SeriesState` (JSON), `step()`, `run()`;
  no-look-ahead, determinism and step-vs-run property tests.

### Added (Day 1, 5 Nov 2026)
- Repository skeleton in the feature-based layout of ADR-0001 (engine, backend, web, admin-web, deploy, config, docs).
- Docker Compose for proxy, web, admin-web, api, worker, postgres and redis with health checks; Caddyfile; `.env.example`.
- `tradelens_engine` primitives, test-first: candle type, settings and allowed values, settings hash,
  integer ATR and comparisons, combined score, deterministic IDs, New York day/week/session keys.
- Backend: `GET /healthz`, worker heartbeat and health check, `python -m tradelens.cli doctor|seed`.
- Alembic migration 0001 (market data and engine output tables, append-only and guard triggers).
- Config: 11 instruments, 2 trading calendars, rule version r1.0 with 4 presets, plans and prices (CR-003).
- Quality gates: ruff, mypy (strict for the engine), import-linter contracts, architecture test, pre-commit.
- Docs: coding standards, onboarding, module map, ADR-0001 and AD-01..AD-14.
- Review fixes (ecc:python-reviewer): strict HH:MM parsing, validated rule constants, guards on presets and
  liquidity levels, TRUNCATE blocked on append-only tables, rule-version FKs and timeframe checks, seed drift
  detection and clean exit codes, request-ID middleware, Redis client closed after health checks.
