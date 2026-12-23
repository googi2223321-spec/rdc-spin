# Admin parity audit — 2026-12-24

This audit compares the original `legacy/app.py` `/admin` POST actions with the active Axum handler in `src/main.rs`.

## Confirmed gaps

The original admin handler supports `chat_clear`, `gift_all`, `reset_pw`, `wipe`, and `delete_user`. These operations are not implemented in the Rust `admin_page` match statement.

There are also action-name differences that require explicit compatibility or template changes:

- Original Python uses `send_notification`; Rust currently accepts `notify`.
- Original Python uses `delete` for prize deletion; Rust currently accepts `delete_prize`.

The Rust admin page is therefore not functionally equivalent to the original admin panel. The route existing at `/admin` does not mean every admin operation has been migrated.

## Important security / correctness follow-up

Before implementing destructive admin actions, define and test their transaction behavior against the schema, including dependent records (`spins`, `coinflips`, `crash_bets`, `mine_games`, `pig_runs`, `chat_messages`, `notifications`, `gift_transfers`, `promo_uses`, and `balance_transactions`). Ensure owner accounts and the configured secret admin account cannot be wiped or deleted. Password reset must invalidate existing sessions and reveal a temporary password only once.

## Scope and limitations

This is a static source comparison. It does not prove that the implemented actions compile, execute, or enforce authorization correctly at runtime. Do not treat this report as a release approval.
