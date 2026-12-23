#!/usr/bin/env python3
"""Conservative source-shape checks; this does not replace rustc/cargo tests."""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
main = (root / "src/main.rs").read_text(encoding="utf-8")
lib = (root / "rust/src/lib.rs").read_text(encoding="utf-8")
auth = (root / "src/auth.rs").read_text(encoding="utf-8")

checks = {
    "Mines locks are per-user": main.count("hashtextextended('mines:' || $1::text, 0)") == 3,
    "No old global Mines lock remains": "bind(7002_i64)" not in main,
    "Chat send returns message object": '"message":{"id"' in main and '"username":username' in main,
    "Profile API provides frontend history fields": all(x in main for x in ['"positive":', '"date":date_fmt', '"ts":ts']),
    "Mines cashout guards BIGINT overflow": "balance::numeric+$1::numeric<=9223372036854775807" in main,
    "Coinflip bounds use NUMERIC arithmetic": "balance::numeric+$1::numeric>=0 AND balance::numeric+$1::numeric<=9223372036854775807" in main,
    "Rust library forbids unsafe code": "#![forbid(unsafe_code)]" in lib,
    "Rust auth bounds scrypt parameters": "if n != 32_768 || r != 8 || p != 1 || salt.len() != 16" in auth,
}
for label, ok in checks.items():
    print(f"{'PASS' if ok else 'FAIL'}: {label}")
if not all(checks.values()):
    raise SystemExit(1)
print(f"Rust static source checks: {len(checks)}/{len(checks)} passed (not a compilation test).")
