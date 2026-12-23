# RADMAIL SPIN — Rust migration

The active server implementation is Rust (`rust/src/main.rs`) using Axum, SQLx/PostgreSQL and MiniJinja. The existing frontend assets in `static/` and root `app.js` / `app.css` are retained without visual redesign.

## Run

Required environment variables:

- `APP_SECRET` — random secret, minimum 32 bytes.
- `DATABASE_URL` — PostgreSQL connection URL.
- `PORT` — supplied by Render; local default is `8000`.
- `BIND_ADDR` — optional override for the listen address.

```sh
cargo run --release
```

Or build the Docker image with `docker build -t radmail-spin .`. The Dockerfile uses Rust 1.89 and generates a lockfile during the image build because the supplied archive did not contain `Cargo.lock`. For reproducible deployments, generate and commit `Cargo.lock` from a Rust 1.89+ environment.

## Migration warning

This is a staged migration, not a production-ready full replacement. The original Flask source is retained under `legacy/` as a reference. The Rust service currently has the server foundation, PostgreSQL core schema initialization, the original shared HTML layout, unchanged static assets, and domain primitives. Many application routes are registered but intentionally return HTTP 501 until their business logic is ported. See [RUST_MIGRATION.md](RUST_MIGRATION.md) for the exact status. Do not switch production traffic to this build yet.
