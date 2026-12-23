# Rust compile fixes — 2026-12-24

Applied to `src/main.rs`:

1. `mines_multiplier`: changed the denominator from `25 - n as f64` to
   `25.0 - n as f64`, so floating-point arithmetic is type-consistent.
2. `redeem_promo`: changed the handler return type from `Response` to the
   project's `Res` alias (`Result<Response, Error>`), allowing SQLx `?`
   propagation. Early response branches now return `Ok(response)`, including
   the `require_user` error branch.

No gameplay or payout formulas were otherwise changed.

Validation limitation:
The execution environment used for this edit does not have `cargo` or `rustc`
installed. Therefore the source-level fixes were inspected, but a Cargo build,
Clippy run, and Rust tests have NOT been run. Please run `cargo check` in the
Rust-enabled build environment before deploying.
