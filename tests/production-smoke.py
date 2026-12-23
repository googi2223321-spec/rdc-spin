#!/usr/bin/env python3
"""Runtime smoke test. Requires installed requirements and a reachable PostgreSQL DATABASE_URL."""
import os

os.environ.setdefault("COOKIE_SECURE", "0")

import app as application  # noqa: E402  (imports app after test environment is prepared)

client = application.app.test_client()

health = client.get("/health")
assert health.status_code == 200, (health.status_code, health.get_data(as_text=True))
assert health.get_json() == {"status": "ok", "database": "ok"}

for path in ("/login", "/register"):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)

static = client.get("/static/app.js")
assert static.status_code == 200, (static.status_code, "static/app.js not served")

# Every state-changing browser POST must carry the session CSRF token.
csrf = client.post("/login", data={"username": "nobody", "password": "invalid"})
assert csrf.status_code == 400, (csrf.status_code, "POST without CSRF token was not rejected")

print("PASS: Flask import/startup, PostgreSQL health, login/register pages, static assets and CSRF rejection")
