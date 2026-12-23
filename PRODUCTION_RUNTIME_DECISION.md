# Production runtime decision

The production entrypoint is the original Flask application (`app.py`) served by Gunicorn.
This is intentional: it preserves the complete existing server-side game, account,
admin, database and Telegram behavior while the Rust port remains experimental.

The production Docker image uses Python 3.12, installs `requirements.txt`, copies
`app.py` and `static/`, and starts Gunicorn on `0.0.0.0:$PORT`. It does not copy
or execute `legacy/` or the Rust source tree. `legacy/app.py` is retained only
as a byte-for-byte reference for migration and parity checks.

## Verification

Run `./check-project.sh` for local static checks. CI additionally installs the
production dependencies, starts PostgreSQL, imports the application (which
runs schema initialization), checks `/health`, exercises login/register page
rendering and static assets, verifies CSRF rejection, builds the Docker image,
and runs the container against CI PostgreSQL.

A successful CI run is required before deployment. It does not replace a live
Render smoke test or browser end-to-end testing of every game and admin action.
