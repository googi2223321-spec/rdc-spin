# RADMAIL SPIN Rust migration progress

Last updated: 2026-12-24

## This work batch

- Implemented the five Mines endpoints in Axum: `GET /mines`, `GET /mines/state`, `POST /mines/start`, `POST /mines/pick`, `POST /mines/cashout`.
- Added `templates/mines.html`, matching the existing `static/app.js` selectors and request payloads.
- Kept the original PostgreSQL representation (`mines` and `opened` are JSON strings in TEXT columns).
- Added CSRF checks to all Mines POST endpoints, authenticated-user checks, stake and cell bounds, a transaction advisory lock, `FOR UPDATE` on the active game, and one-time state transition before payout.
- Kept mine positions private while the game is active; positions are returned only after a mine hit or cashout, as expected by the existing client.
- Added a pure multiplier helper and unit tests for invalid bounds and payout math.

## Validation performed

- `node --check static/app.js`: passed.
- `scripts/route-audit.py`: now reports only the 5 Crash routes and Telegram webhook missing (6 path/method combinations).
- Source delimiter sanity check: balanced braces and parentheses.
- ZIP integrity: checked when creating this backup.

## Not validated

- Rust compilation and Rust unit tests: unavailable because this environment has no `cargo`, `rustc`, or `rustfmt`.
- PostgreSQL integration, concurrency, browser interaction, and payout equivalence against a live instance have not been tested.
- This project is not release-ready. Crash and Telegram are still missing, and all routes need integration testing.

## This work batch — Telegram webhook (2026-12-24)

- Added `POST /telegram/webhook` in Axum.
- Requires `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET`; absent token returns 404 and absent/invalid secret returns 403.
- Validates the Telegram secret header with a constant-time byte comparison.
- Handles `/start` and `/help`; `/start` provides a Telegram Web App button only when `TELEGRAM_PUBLIC_URL` is HTTPS.
- Added HTTPS-only, 8-second-timeout Telegram API client and best-effort `setWebhook` during startup.
- Added `reqwest` with Rustls TLS; no insecure HTTP transport is enabled.

## Validation performed

- `scripts/static-check.sh`: passed (JavaScript syntax).
- `scripts/route-audit.py`: now reports only five missing Crash routes; Telegram webhook is present.
- Rust source delimiter smoke check: balanced parentheses, braces, and brackets.
- ZIP integrity checked for this backup.

## Not validated

- Rust compilation and unit tests remain unverified because `cargo`/`rustc` are unavailable.
- Telegram API behavior requires real bot credentials and a deployed HTTPS URL; not exercised here.
- Crash remains unimplemented; project is not release-ready.

## 2026-12-24 — Crash route implementation

- Added the Crash page and all five Axum handlers: `/crash`, `/crash/state`, `/crash/wait/:round_id`, `/crash/bet`, `/crash/cashout`.
- Added shared PostgreSQL advisory transaction locking (`7001`) for round transitions, bet placement, and cashout to serialize competing state changes.
- Kept `crash_at` out of active-round state responses; it is disclosed only after a round is marked crashed.
- Added balance ledger entries for stakes and payouts, guarded status transitions, CSRF validation for POST handlers, and bounded 20-second long polling.
- Added a pure multiplier helper and unit tests. Tests have not been executed because `cargo`/`rustc` are unavailable.
- Static route audit reports no missing source route paths or methods. This does not establish runtime correctness.
