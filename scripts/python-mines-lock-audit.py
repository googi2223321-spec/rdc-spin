#!/usr/bin/env python3
"""Static guard for per-user Mines transaction locking in the production Flask app."""
from pathlib import Path

source = Path("app.py").read_text(encoding="utf-8")
legacy = Path("legacy/app.py").read_text(encoding="utf-8")
assert source == legacy, "legacy/app.py must remain a byte-for-byte reference copy"

lock = "pg_advisory_xact_lock(hashtextextended('mines:' || ?::text, 0))"
assert source.count(lock) == 3, "Expected per-user locks in Mines start, pick and cashout"
assert source.count('c.execute("SELECT pg_advisory_xact_lock(7002)")') == 1, (
    "Registration must retain its separate fixed advisory lock"
)

for marker in ("def mines_start():", "def mines_pick():", "def mines_cashout():"):
    start = source.index(marker)
    segment = source[start:start + 1800]
    assert lock in segment, f"Missing per-user lock near {marker}"

print("PASS: Python production Mines operations use per-user advisory locks")
print("PASS: registration retains its separate advisory lock")
