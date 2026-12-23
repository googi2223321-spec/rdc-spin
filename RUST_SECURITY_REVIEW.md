# RADMAIL SPIN — Rust source-level security review

Scope: `src/main.rs`, `src/auth.rs`, `rust/src/lib.rs`, `schema.sql`, templates and browser assets. This is a source review, not a penetration test.

## Controls observed

- Private authenticated session cookie, session expiry and `session_version` invalidation.
- CSRF token checks on state-changing form handlers.
- Scrypt password hashing moved to `spawn_blocking` and bounded by a semaphore.
- Parameterized SQL for user-controlled values.
- Transactional balance updates and a balance journal in implemented wagering and transfer flows.
- Server-side role checks for administrative operations.
- Telegram webhook secret-header validation; Telegram API client is HTTPS-only with a timeout.
- Request body limit, HTML autoescaping for `.html` templates, and response security headers.

## Finding fixed in this audit

- **Mines global lock contention:** all users' Mines operations and account registration previously shared advisory lock key `7002`. This serialized unrelated players and could let routine game activity delay registration. Mines now uses a transaction-scoped advisory lock derived from the individual user ID. Registration retains the separate fixed lock key.

## Remaining risks and gaps

1. Rust compilation, formatting, unit tests and Clippy have not been run: this environment has no Rust toolchain.
2. No live PostgreSQL integration, concurrent wagering test, browser E2E test, or staging deployment has been run.
3. The in-memory rate limiter is process-local; multiple instances do not share counters.
4. Crash round progression is request-driven and should be tested under real traffic.
5. Rust admin parity is incomplete. Static comparison found legacy actions not present in the Rust handler: `chat_clear`, `delete`, `delete_user`, `gift_all`, `reset_pw`, `send_notification`, and `wipe`.
6. Telegram behavior requires real bot credentials, HTTPS public URL and Telegram-side verification.
7. Verify CSP and Telegram Mini App behavior in a real Telegram client.
8. The route audit checks declarations only; it does not prove complete feature parity or correct handler/template/frontend behavior.

## Required Rust release gates

```bash
cargo fmt --check
cargo test --all-targets
cargo clippy --all-targets -- -D warnings
cargo build --release
```

Then use a disposable PostgreSQL database to test registration/login, all game state transitions, duplicate requests, simultaneous bets/cashouts, transfers, promo redemption, admin privilege boundaries, and webhook validation. Follow with browser E2E and a staging deployment. Until then, keep the current Python production runtime.
