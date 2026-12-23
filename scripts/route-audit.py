#!/usr/bin/env python3
"""Static Flask -> Axum route/method audit. This is not a runtime test."""
from pathlib import Path
import re, sys
root = Path(__file__).resolve().parents[1]
legacy = (root / "legacy/app.py").read_text(encoding="utf-8")
rust = (root / "src/main.rs").read_text(encoding="utf-8")
# Flask defaults to GET; explicit methods are authoritative.
flask = {}
for match in re.finditer(r'@app\.route\(["\']([^"\']+)["\'](?:,\s*methods=\[([^\]]+)\])?\)', legacy):
    path, methods = match.groups()
    flask[path] = set(re.findall(r'["\']([A-Z]+)["\']', methods)) if methods else {"GET"}
# Axum chained .route("/x", get(foo).post(bar)) registrations.
axum = {}
for match in re.finditer(r'\.route\(["\']([^"\']+)["\']\s*,\s*([^\n]+)', rust):
    path, expr = match.groups()
    methods = set()
    for verb in ("get", "post", "put", "patch", "delete", "head", "options"):
        if re.search(rf'\b{verb}\s*\(', expr): methods.add(verb.upper())
    axum[path] = methods

def norm(path):
    path = re.sub(r'<(?:int:)?([^>]+)>', r':\1', path)
    return path.rstrip("/") or "/"
flask_n = {norm(k): v for k,v in flask.items()}
axum_n = {norm(k): v for k,v in axum.items()}
missing = sorted(set(flask_n)-set(axum_n))
method_gaps = sorted((p, sorted(m-axum_n.get(p,set()))) for p,m in flask_n.items() if p in axum_n and m-axum_n[p])
print(f"Flask routes: {len(flask_n)}; Axum routes: {len(axum_n)}")
print("Missing paths:")
for p in missing: print(f"  {p} [{', '.join(sorted(flask_n[p]))}]")
print("Missing methods:")
for p, methods in method_gaps: print(f"  {p}: {', '.join(methods)}")
if missing or method_gaps: sys.exit(1)
