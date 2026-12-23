//! Pure domain primitives being migrated from the legacy Flask application.
//! No I/O, global state, or unsafe code lives in this crate.

#![forbid(unsafe_code)]

use std::time::Duration;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    User,
    Moderator,
    Admin,
    Owner,
}

impl Role {
    pub const fn rank(self) -> u8 {
        match self {
            Self::User => 0,
            Self::Moderator => 1,
            Self::Admin => 2,
            Self::Owner => 3,
        }
    }

    pub const fn can_manage(self, target: Self) -> bool {
        self.rank() > target.rank()
    }

    pub const fn can_open_admin(self) -> bool {
        self.rank() >= Self::Moderator.rank()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValidationError {
    InvalidUsername,
    InvalidPassword,
    InvalidStake,
    InvalidMineCount,
    InvalidMultiplier,
    Overflow,
}

pub fn validate_username(value: &str) -> Result<(), ValidationError> {
    let len = value.chars().count();
    if !(3..=30).contains(&len)
        || !value.chars().all(|c| {
            c.is_ascii_alphanumeric()
                || ('А'..='Я').contains(&c)
                || ('а'..='я').contains(&c)
                || matches!(c, 'Ё' | 'ё' | '_' | '.' | '-')
        })
    {
        return Err(ValidationError::InvalidUsername);
    }
    Ok(())
}

pub fn validate_password(value: &str) -> Result<(), ValidationError> {
    if !(10..=128).contains(&value.chars().count()) {
        return Err(ValidationError::InvalidPassword);
    }
    Ok(())
}

pub fn validate_stake(stake: i64, maximum: i64) -> Result<i64, ValidationError> {
    if stake < 1 || maximum < 1 || stake > maximum {
        return Err(ValidationError::InvalidStake);
    }
    Ok(stake)
}

pub fn validate_mine_count(count: u8) -> Result<u8, ValidationError> {
    if !(1..=24).contains(&count) {
        return Err(ValidationError::InvalidMineCount);
    }
    Ok(count)
}

/// Returns the house-adjusted mines multiplier for a given number of safe picks.
pub fn mines_multiplier(mine_count: u8, safe_picks: u8) -> Result<f64, ValidationError> {
    validate_mine_count(mine_count)?;
    if safe_picks == 0 || safe_picks > 25 - mine_count {
        return Err(ValidationError::InvalidMineCount);
    }
    let mut probability = 1.0_f64;
    for n in 0..safe_picks {
        probability *= f64::from(25 - mine_count - n) / f64::from(25 - n);
    }
    if !probability.is_finite() || probability <= 0.0 {
        return Err(ValidationError::InvalidMultiplier);
    }
    let multiplier = (0.97 / probability * 10_000.0).round() / 10_000.0;
    if multiplier.is_finite() && multiplier >= 1.0 {
        Ok(multiplier)
    } else {
        Err(ValidationError::InvalidMultiplier)
    }
}

/// Computes a bounded payout using floor semantics, matching the existing game.
pub fn payout_floor(stake: i64, multiplier: f64) -> Result<i64, ValidationError> {
    if stake < 0 || !multiplier.is_finite() || multiplier < 0.0 {
        return Err(ValidationError::InvalidMultiplier);
    }
    // Preserve the exact identity case: i64::MAX is not exactly representable
    // as f64 and rounds up to 2^63 when converted.
    if multiplier == 1.0 {
        return Ok(stake);
    }
    let raw = (stake as f64) * multiplier;
    // `i64::MAX as f64` is 2^63, so equality is already out of range.
    if !raw.is_finite() || raw >= i64::MAX as f64 {
        return Err(ValidationError::Overflow);
    }
    Ok(raw.floor() as i64)
}

pub fn crash_multiplier(elapsed: Duration) -> f64 {
    (elapsed.as_secs_f64().max(0.0) * 0.16).exp().clamp(1.0, 99.99)
}

/// Constant-time equality for secrets of equal length.
pub fn constant_time_eq(left: &[u8], right: &[u8]) -> bool {
    if left.len() != right.len() {
        return false;
    }
    left.iter()
        .zip(right.iter())
        .fold(0_u8, |diff, (a, b)| diff | (a ^ b))
        == 0
}

pub fn normalize_promo_code(value: &str) -> Option<String> {
    let normalized = value.trim().to_ascii_uppercase();
    if normalized.is_empty()
        || normalized.len() > 40
        || !normalized
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return None;
    }
    Some(normalized)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn role_hierarchy_is_strict() {
        assert!(Role::Owner.can_manage(Role::Admin));
        assert!(!Role::Admin.can_manage(Role::Admin));
        assert!(Role::Moderator.can_open_admin());
        assert!(!Role::User.can_open_admin());
    }

    #[test]
    fn username_and_password_boundaries() {
        assert!(validate_username("Игрок_123").is_ok());
        assert!(validate_username("ab").is_err());
        assert!(validate_username("a".repeat(31).as_str()).is_err());
        assert!(validate_password("long-password").is_ok());
        assert!(validate_password("short").is_err());
    }

    #[test]
    fn stakes_are_bounded() {
        assert_eq!(validate_stake(1, 100_000), Ok(1));
        assert!(validate_stake(0, 100_000).is_err());
        assert!(validate_stake(100_001, 100_000).is_err());
    }

    #[test]
    fn mines_math_matches_house_edge() {
        let multiplier = mines_multiplier(5, 1).unwrap();
        assert!((multiplier - 1.2125).abs() < 0.0001);
        assert!(mines_multiplier(25, 1).is_err());
    }

    #[test]
    fn payout_rejects_non_finite_and_overflow() {
        assert_eq!(payout_floor(100, 1.5), Ok(150));
        assert!(payout_floor(100, f64::NAN).is_err());
        assert!(payout_floor(i64::MAX, 10.0).is_err());
        assert_eq!(payout_floor(i64::MAX, 1.0), Ok(i64::MAX));
        assert!(payout_floor(i64::MAX - 1, 2.0).is_err());
    }

    #[test]
    fn crash_multiplier_stays_within_game_cap() {
        assert_eq!(crash_multiplier(Duration::from_secs(10_000)), 99.99);
        assert_eq!(crash_multiplier(Duration::ZERO), 1.0);
    }

    #[test]
    fn secret_comparison_and_promo_normalization() {
        assert!(constant_time_eq(b"secret", b"secret"));
        assert!(!constant_time_eq(b"secret", b"secreT"));
        assert_eq!(normalize_promo_code(" bonus_2026 "), Some("BONUS_2026".into()));
        assert!(normalize_promo_code("bad code").is_none());
    }
}
