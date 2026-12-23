# RADMAIL SPIN — runtime and Rust migration audit

Date: 2026-12-24

## Actual production entrypoint in this workspace

- `Dockerfile` uses `python:3.12-slim`, installs `requirements.txt`, copies `app.py` and `static/`, and starts Gunicorn.
- `render.yaml` selects the Docker runtime.
- `Procfile` also starts Gunicorn.
- Therefore the deployable production runtime in this workspace is Python/Flask. The Rust Axum server in `src/main.rs` is a migration candidate and is **not** built or launched by the current production Dockerfile.
- `legacy/app.py` is a reference copy; `app.py` and `legacy/app.py` are byte-for-byte identical.

## Rust source reviewed

- Binary: `src/main.rs` (Axum + SQLx).
- Library: `rust/src/lib.rs` (domain helpers).
- Password helpers: `src/auth.rs`.
- Schema: `schema.sql`.
- Templates and browser assets: `templates/`, `static/`.

## Changes made in this audit

- Changed Mines advisory locking from one global lock shared by every user to a transaction-scoped lock derived from the current user ID. This prevents unrelated players' Mines operations from unnecessarily serializing each other.
- Kept the registration lock key separate from Mines game locks.

## Static checks

- Python route/runtime checks pass in the current environment.
- Rust route inventory finds 31 source Flask paths plus 2 JSON API routes. This only checks route declarations, not handler behavior.
- Static admin-action comparison reports missing legacy actions: `chat_clear`, `delete`, `delete_user`, `gift_all`, `reset_pw`, `send_notification`, and `wipe`. Rust admin parity is incomplete.
- The Rust source was manually reviewed for authentication/session handling, CSRF checks, SQL parameterization, balance transactions, game state transitions, admin role checks, Telegram webhook validation, and response headers.

## Not verified

- `cargo`, `rustc`, `rustfmt`, Docker, and a live PostgreSQL server are unavailable in this environment.
- Rust formatting, compilation, tests, Clippy, database integration, concurrent gameplay, browser E2E, Telegram, and deployment were not executed.
- Do not deploy the Rust binary as production until those gates pass and the listed admin parity gaps are resolved.
