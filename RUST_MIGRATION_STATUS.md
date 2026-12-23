# RADMAIL SPIN — Rust migration status

## Actual production runtime

- Production Docker image: Python 3.12 + Flask (`app.py`) + Gunicorn.
- `render.yaml` selects Docker; `Procfile` also starts Gunicorn.
- Rust/Axum (`src/main.rs`) is a migration candidate and is not launched by the current production configuration.
- The browser frontend remains HTML/CSS/JavaScript served by the Python production backend.

## Rust implementation reviewed

The Rust source contains handlers for authentication, wheel/spin, Crash, Mines, Coinflip, promo redemption, gifts/transfers, chat, profile, settings, leaderboard, notifications, admin operations, Telegram webhook, health check, and static assets. Route presence is not proof of working feature parity.

## Findings and changes in this audit

- Mines transaction locks are now scoped per user rather than globally shared by every player's game and registration.
- Mines cashout now checks BIGINT balance overflow before crediting a payout.
- Coinflip balance bounds now use NUMERIC arithmetic to avoid overflowing an intermediate BIGINT expression.
- Chat send now returns the message object expected by `static/app.js`; it reads the user's censor preference before inserting so a preference lookup failure cannot produce a false error after saving the message.
- Profile API now returns the history fields expected by the frontend (`date`, `ts`, `positive`, formatted `result`) and includes Crash entries.
- Rust domain helper payout bounds and Crash multiplier cap were hardened, with additional unit tests authored.

## Known incomplete or unverified work

- Rust compilation, formatting, unit tests, Clippy, release build, PostgreSQL integration, concurrency tests, browser E2E, Telegram testing and staging deployment have not been run in this environment.
- Static admin comparison still identifies missing legacy actions: `chat_clear`, `delete`, `delete_user`, `gift_all`, `reset_pw`, `send_notification`, and `wipe`.
- The in-memory rate limiter is process-local; multi-instance deployments need shared rate limiting.
- The Rust migration must not replace the Python runtime until it passes the release gates and behavior parity tests.

## Checks available here

- `./check-project.sh` runs Python runtime checks plus Rust source-shape checks.
- `python scripts/route-audit.py` checks route declarations only.
- `python scripts/admin-parity-audit.py` provides a conservative static comparison of admin action names.
- Rust-specific required commands remain `cargo fmt --check`, `cargo test --all-targets`, `cargo clippy --all-targets -- -D warnings`, and `cargo build --release` in a Rust toolchain environment.
