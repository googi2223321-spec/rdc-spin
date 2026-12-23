# Rust migration status

## Browser logic now implemented in Rust/WASM
`client-wasm/src/lib.rs` contains the browser application logic:
- snowfall particles and reduced-motion handling;
- confirmation handling and responsive admin table labels;
- online counter polling and API response handling;
- stake quick-select buttons;
- fast-spin preference persistence;
- wheel form submission, CSRF serialization, response parsing, sequence refresh, wheel animation, result display, balance animation, win effects;
- Telegram Mini App setup: platform classes, colors, viewport sync, ready/expand and viewport event subscriptions.

## Intentionally unchanged
- HTML templates and CSS: presentation and markup.
- Images, icons and WOFF2 fonts: binary visual assets.
- SQL schema: database schema, not runtime application logic.
- Telegram's official WebApp SDK remains included as a vendor script. Rust/WASM calls its public API.
- `static/app.js` is only a bootstrap that loads the generated wasm-bindgen module. `legacy-app.js` and `legacy-tg-miniapp.js` are compatibility fallback copies used only if the WASM bundle is absent or fails to load.

## Build and deployment
Run `./build-wasm.sh` from the repository root and include generated `static/pkg/` in the deployed artifact. The Render build command is `cargo build --release && ./build-wasm.sh`. The WASM bundle is not checked into the source archive; without running the build script the loader intentionally falls back to the original client so the current website remains usable.

## Verification limitation
CSS, images, fonts, and primary page templates were verified unchanged against the uploaded archive. The JS bootstrap and fallback files pass `node --check`. The ZIP passes its integrity check. `cargo`, `rustc`, and `wasm-pack` are not installed/accessible in the execution environment, so Rust compilation, cargo tests, WASM build, database integration tests, and browser/Telegram end-to-end checks could not be run. This source package is not represented as fully build-verified.
