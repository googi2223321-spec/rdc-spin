# Security review — RADMAIL SPIN

## Changes in this revision

- Added a mutex around the in-memory sliding-window rate limiter so concurrent Gunicorn threads cannot race while mutating its dictionary and timestamp lists.
- Replaced global rate-limit dictionary reset with stale-key cleanup. Active buckets are preserved.
- Truncated login identifiers before database lookup.
- Reviewed the existing Crash state transition path: `crash_round_state` acquires the PostgreSQL advisory transaction lock used by bet/cashout/state operations.
- Corrected gzip negotiation to honor a valid `q` weight rather than treating every `gzip` token as accepted.
- Reduced Gunicorn thread count from 64 to 8 to better match the PostgreSQL pool size and avoid a large number of blocked DB waiters.
- Kept parameterized SQL for user-controlled values; dynamic table names used in admin deletion are a fixed internal allowlist.
- Preserved CSRF validation for normal POST routes and the independent Telegram webhook secret check.
- Preserved secure, HttpOnly, SameSite=Lax session cookies and existing response security headers.
- Added Rust pure-domain primitives with boundary tests for role hierarchy, username/password validation, stakes, mines multipliers, payouts, constant-time secret comparison and promo normalization.

## Findings / residual risks

1. **Rate limiting is process-local.** It is thread-safe now, but each process/instance has its own counters. Deployments with multiple workers or instances need a shared Redis/PostgreSQL limiter.
2. **Crash and other game flows need integration testing under concurrent load.** The added advisory lock narrows a race window, but no real PostgreSQL concurrency test could be run in this environment.
3. **Rust core is not yet wired into the Flask runtime.** The app's HTTP routes and PostgreSQL operations still run in Python. This is a migration foundation, not a completed Rust rewrite.
4. **No Rust toolchain is installed in this environment.** `cargo test`, `cargo fmt`, and `cargo clippy` have not been executed.
5. **No production secrets should be stored in source control.** Set `APP_SECRET`, `DATABASE_URL`, and administrator credentials in the hosting provider's secret environment settings.
6. **Proxy trust must match the hosting topology.** `ProxyFix` currently trusts one forwarded address/proto hop, which should be reviewed if the app is moved behind a different proxy chain.
7. **Security headers and CSP should be validated against the deployed Telegram Mini App.** Avoid broadening CSP without a concrete compatibility requirement.

## Recommended CI checks

```bash
python -m compileall -q .
cargo fmt --check
cargo test
cargo clippy --all-targets -- -D warnings
```

Also run integration tests against a disposable PostgreSQL database and browser end-to-end tests for login, each game, admin role boundaries, and Telegram Mini App startup.
