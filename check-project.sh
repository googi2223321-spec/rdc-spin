#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

python -m py_compile app.py legacy/app.py scripts/*.py tests/*.py
cmp -s app.py legacy/app.py
node --check static/app.js
node --check static/tg-miniapp.js
bash -n check-project.sh scripts/*.sh
python scripts/runtime-language-audit.py
python scripts/rust-static-audit.py
python scripts/python-mines-lock-audit.py
bash scripts/check-python-runtime.sh
printf '\nPASS: Python production static checks completed.\n'
printf 'NOTE: PostgreSQL-backed smoke test is run in CI; live Render and browser game E2E still require deployment.\n'
