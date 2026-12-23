# RADMAIL SPIN migration gaps

Static route audit on 2026-12-24 reports all 31 Flask route paths and HTTP methods represented by Axum routes in `src/main.rs` (33 Axum route declarations, including separated API paths). This is route coverage only, not behavioral equivalence or release certification.

## Remaining validation before release

1. Compile release binary with the pinned Cargo dependencies and run `cargo test`.
2. Apply `schema.sql` to a clean PostgreSQL database and test repeat application.
3. Exercise every route with authenticated, unauthenticated, banned, and role-restricted accounts.
4. Test concurrent bets/cashouts and verify a single ledger entry per payout for every game.
5. Test CSRF, session rotation, request limits, malformed forms, database outage behavior, and Telegram webhook authentication.
6. Compare every game payout, odds calculation, timing rule, and user-facing response against the Python implementation.
7. Run browser-based end-to-end tests for every page and Telegram Mini App behavior.

Do not treat route coverage or static checks as a security certification. The Rust compiler and a live PostgreSQL instance were not available during this work session, so compilation and integration behavior remain unverified.
