# RADMAIL SPIN — production audit and validation report

Date: 2026-12-24
Input: `RADMAIL_SPIN_PYTHON_PRODUCTION_RUNTIME_BACKUP_2026-12-24_19.zip`

## Production runtime

The deployed entrypoint remains Python/Flask (`app.py`) served by Gunicorn. The Dockerfile uses Python 3.12 and does not build or launch the Rust/Axum migration candidate. `app.py` and `legacy/app.py` are kept byte-for-byte identical.

## Change made

The production Python Mines endpoints (`/mines/start`, `/mines/pick`, `/mines/cashout`) previously used one global PostgreSQL advisory lock key (`7002`). That lock also serialized unrelated players and was shared with account registration. Replaced only the three Mines locks with a transaction-scoped, per-user advisory lock using PostgreSQL `hashtextextended('mines:' || user_id::text, 0)`. Registration retains its separate fixed lock. This mirrors the per-user lock strategy already present in the Rust candidate.

Added `scripts/python-mines-lock-audit.py` and wired it into `check-project.sh` to prevent regression. `legacy/app.py` was synchronized as the reference copy.

## Checks completed in this environment

- Python source parsed/compiled with `py_compile` (the command returned exit code 0).
- `app.py` and `legacy/app.py` are byte-for-byte identical.
- `node --check static/app.js` passed.
- `node --check static/tg-miniapp.js` passed.
- `bash -n check-project.sh scripts/*.sh` passed.
- `scripts/runtime-language-audit.py`: 12/12 runtime configuration checks passed; 31 paths / 36 method-path pairs match Flask reference.
- `scripts/rust-static-audit.py`: 8/8 source-level checks passed (not a Rust compilation).
- `scripts/route-audit.py`: no missing Flask paths or methods in static comparison.
- `scripts/python-mines-lock-audit.py`: per-user Mines lock and separate registration lock passed.
- ZIP archive integrity was checked while extracting the source.

## Findings / unresolved release gates

- Rust toolchain is absent (`cargo`, `rustc`, `rustfmt` unavailable): Rust formatting, tests, Clippy and release build were not run.
- PostgreSQL server/client are absent (`postgres`, `psql` unavailable), and Python runtime dependencies (`Flask`, `gunicorn`, `psycopg`, `psycopg_pool`) are not installed in the execution environment. Therefore the production import/startup smoke test and real DB tests were not run.
- Docker/Podman are absent; image build and container smoke test were not run.
- No live gameplay, balance, parallel wagering, browser E2E, Telegram or staging tests were possible.
- Static admin parity still reports seven Rust actions missing: `chat_clear`, `delete`, `delete_user`, `gift_all`, `reset_pw`, `send_notification`, `wipe`. Keep Python as production.
- Rust in-memory rate limiting remains process-local; this is not shared between instances.
- No external penetration test was performed. This is not a security certification.

## Required before release / deployment

Run the checked-in CI workflow with PostgreSQL; then run `cargo fmt --check`, `cargo test --all-targets`, `cargo clippy --all-targets -- -D warnings`, `cargo build --release`, disposable-PostgreSQL integration tests, concurrent game/balance tests, browser E2E, Telegram verification and staging smoke tests. Do not switch production to Rust until all release gates and admin parity gaps are resolved.
