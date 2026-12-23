# Rust migration status

## Implemented in Rust
- Axum HTTP server and static asset serving.
- SQLx PostgreSQL connection pool and additive creation of the core tables.
- MiniJinja rendering using the exact original shared `BASE` layout extracted from Flask.
- `/health` database connectivity check.
- Existing domain validation and game-math primitives in `rust/src/lib.rs`.
- Request body cap and HTTP tracing.

## Not yet ported
The original Flask application contains 31 routes and embeds page bodies in Python functions. The current Rust server registers those URLs, but the following behaviors still need full Rust implementations: authentication/session cookies, CSRF, account/profile/settings, chat, online presence, wheel, coinflip, promo/gift, crash, mines, admin, notifications, leaderboard, and Telegram webhook. Endpoints that mutate state currently return 501 to prevent fake success.

## UI preservation
All original CSS, JavaScript, images, fonts, and the shared base HTML layout are kept unchanged. Individual page bodies still need extraction into MiniJinja templates before the visual interface can be considered preserved end-to-end.

## Production gate
Do not deploy as a replacement until `cargo test`, `cargo build --release`, PostgreSQL integration tests, authentication/authorization tests, game transaction tests, and browser visual regression checks pass.
