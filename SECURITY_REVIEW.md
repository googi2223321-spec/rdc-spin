# RADMAIL SPIN — security and runtime review

## Scope and runtime distinction

The deployable production configuration in this workspace is Python/Flask: `Dockerfile` uses Python 3.12, installs `requirements.txt`, copies `app.py` and `static/`, and launches Gunicorn. `render.yaml` uses Docker and `Procfile` also launches Gunicorn. The Rust/Axum source in `src/` is a migration candidate, not the current production server.

`app.py` and `legacy/app.py` are byte-for-byte identical. The current static project checks confirm the production configuration and route inventory, but do not replace runtime or penetration testing.

## Rust source-level review

The Rust review covers `src/main.rs`, `src/auth.rs`, `rust/src/lib.rs`, `schema.sql`, templates and the shared browser JavaScript. Controls observed include private session cookies, expiry and session-version invalidation, CSRF checks on state-changing forms, bounded scrypt work, parameterized SQL, transaction-based balance changes, server-side role checks, Telegram webhook secret validation, HTML autoescaping, request-body limits and security headers.

Changes made during the latest source audit:

- Per-user Mines advisory locks replace a global lock that serialized unrelated players.
- Mines cashout has an explicit balance-overflow guard.
- Coinflip bound checks use NUMERIC arithmetic.
- Chat send response now matches the shared frontend contract and reads censor preferences before inserting.
- Profile API output now matches the frontend's expected game-history fields.
- Rust payout helper overflow handling and Crash multiplier cap were hardened.

## Outstanding risks

1. No Rust toolchain is installed here; `cargo fmt`, `cargo test`, Clippy and release compilation remain unverified.
2. No live PostgreSQL integration, concurrent gameplay, browser E2E, Telegram, or staging deployment tests were run.
3. Static admin parity still shows missing actions: `chat_clear`, `delete`, `delete_user`, `gift_all`, `reset_pw`, `send_notification`, and `wipe`.
4. The Rust in-memory rate limiter is process-local and is not shared across instances.
5. Crash round progression is request-driven and needs operational testing.
6. The Python production smoke test requires dependencies and PostgreSQL; those services were unavailable locally. CI workflow is configured but its result has not been observed.
7. No external penetration test has been performed. Do not describe this review as a security certification.

## Release gates

Keep Python as production until the Rust binary passes `cargo fmt --check`, `cargo test --all-targets`, `cargo clippy --all-targets -- -D warnings`, `cargo build --release`, disposable-PostgreSQL integration tests, concurrent balance/game tests, browser E2E, Telegram validation and staging deployment.
