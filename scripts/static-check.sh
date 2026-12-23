#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
command -v node >/dev/null || { echo 'SKIP: node is not installed'; exit 2; }
node --check static/app.js
if [ -f app.js ]; then node --check app.js; fi
printf 'PASS: JavaScript syntax checks completed.\n'
printf '\nRegistered Axum routes:\n'
grep -oE '\.route\("[^"]+"' src/main.rs | sed 's/\.route(//;s/^"//;s/"$//' | sort -u
