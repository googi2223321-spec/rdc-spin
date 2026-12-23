# Security review — source-level pass

## Security changes
- Minijinja HTML auto-escaping enabled for `.html` templates. The base layout marks only the already-rendered page body as trusted HTML; ordinary values are escaped.
- Added Permissions-Policy and same-origin Cross-Origin-Resource-Policy headers.
- Password verification accepts only the application's fixed scrypt parameters (N=32768, r=8, p=1), 16-character salts, and 128-character hexadecimal digests. Malformed database hashes cannot request arbitrary KDF resources.
- Prize weights and multipliers are validated before sampling; invalid or non-finite payout values are rejected.
- Payout arithmetic and balance update guard signed 64-bit overflow.
- Rate limiter recovers a poisoned mutex rather than panicking the request handler.
- Existing parameterized SQL, private cookies, CSRF checks, scrypt semaphore, request-size cap, rate limiting, transaction boundaries, CSP, HSTS and browser security headers retained/reviewed.

## Verification status
- 15 source-level migration assertions passed.
- JavaScript loader and both preserved fallback scripts pass `node --check`.
- ZIP archive integrity verified.
- CSS, images, fonts, and login/register/wheel templates compared byte-for-byte with the uploaded source; all unchanged. `base.html` differs only by removing the standalone Telegram JS bootstrap tag, now handled by Rust/WASM.
- **Not verified:** `cargo fmt`, `cargo test`, native `cargo build`, `wasm-pack build`, database integration, and real browser/Telegram tests. The execution environment has Node.js but no `cargo`, `rustc`, or `wasm-pack`. Do not deploy the WASM client as production-verified until these checks pass.

## Remaining operational risks
- The in-memory rate limiter resets on restart and is not shared across service instances; production multi-instance deployments need a shared limiter and trusted proxy/IP handling.
- Deploy behind HTTPS, keep `COOKIE_SECURE` enabled, rotate `SECRET_KEY` if exposed, and run `cargo audit` in CI.
- Existing product features not implemented in the uploaded repository remain out of scope; no new game systems were fabricated.
