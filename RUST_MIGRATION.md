# Rust migration status — 2026-12-23

This repository is **not yet a complete Rust port**. Do not deploy it as a production replacement. The original Python implementation remains under `legacy/app.py` as the behavioral reference.

## Rust foundation currently present

- Axum server entry point: `src/main.rs`.
- SQLx PostgreSQL pool and additive schema initialization from `schema.sql`.
- MiniJinja shared layout and templates for login, registration and wheel.
- Private-cookie session foundation, CSRF field validation on implemented forms, scrypt-compatible password hashing, basic rate limiting.
- Wheel spin transaction and payout path.
- Static asset serving, compression, request size limit and security headers.
- Existing domain primitives and unit tests in `rust/src/lib.rs`.

## Current route coverage

Implemented in Rust (partial behavior): `/health`, `/login`, `/register`, `/logout`, `/wheel`, `/spin`, `/online-ping`. `/` currently redirects to `/wheel` and is **not** the original dashboard.

Not yet ported: `/settings`, `/profile-view/:id`, `/profile/:username`, `/chat/messages`, `/chat/gift`, `/chat/send`, `/crash`, `/crash/state`, `/crash/wait/:id`, `/crash/bet`, `/crash/cashout`, `/mines`, `/mines/state`, `/mines/start`, `/mines/pick`, `/mines/cashout`, `/coinflip`, `/promo`, `/gift`, `/admin`, `/notifications`, `/leaderboard`, `/telegram/webhook`. The original `/` dashboard also remains to be ported.

## Build/deploy fixes in this checkpoint

- Added the missing direct Rust dependencies used by the source (`axum-extra` with private cookies, `scrypt`, `hex`).
- Removed the stale lockfile from a different package configuration; Cargo must resolve a fresh lockfile.
- Fixed the Docker build context so it copies `src/main.rs` and `schema.sql`, rather than attempting to build the unrelated `rust/src/main.rs`.
- The server accepts `APP_SECRET` (preferred) or `SECRET_KEY`.
- Updated Render start command to the actual binary path.

## Production gate

Still required: finish all route and template ports; preserve the original database schema and data; implement Telegram Mini App validation and webhook; verify transaction isolation and idempotency for all games/transfers; add authorization/CSRF tests; run `cargo test` and `cargo build --release`; run PostgreSQL integration tests; test all pages and flows in desktop/mobile Telegram. The current environment has no Rust toolchain, so compilation cannot be verified here.
