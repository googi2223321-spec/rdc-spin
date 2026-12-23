#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/client-wasm"
if ! command -v rustup >/dev/null 2>&1; then
  echo "rustup is required to install the wasm32-unknown-unknown target." >&2
  exit 1
fi
rustup target add wasm32-unknown-unknown
if ! command -v wasm-pack >/dev/null 2>&1; then
  cargo install wasm-pack --locked
fi
wasm-pack build --release --target web --out-dir ../static/pkg --out-name rdc_spin_client
