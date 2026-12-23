# RADMAIL SPIN — Rust migration status

The new executable is an Axum + SQLx + MiniJinja service. Build with `cargo build --release` and run with `APP_SECRET` (at least 32 bytes) and `DATABASE_URL` set.

## Important migration status

This is an in-progress migration, not a feature-complete replacement yet. The current binary initializes the original core PostgreSQL tables, serves the original static assets, renders the extracted original base layout, and exposes the original URL surface. Several state-changing and authenticated endpoints intentionally return HTTP 501 rather than silently pretending to perform an operation. Do not deploy this build as a production replacement until every endpoint below has been ported and the UI has been verified.

The original Python source is retained at the repository root as a migration reference for business rules and embedded page bodies. It is not invoked by the Rust binary.
