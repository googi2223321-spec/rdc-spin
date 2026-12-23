#!/usr/bin/env bash
set -euo pipefail
python -m compileall -q app.py setup_admin.py
node --check app.js
node --check static/app.js
node --check static/tg-miniapp.js
cargo fmt --check
cargo test
