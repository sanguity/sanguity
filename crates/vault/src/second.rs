//! The second sign-in step

use crate::error::VaultError;
use crate::password::Secret;

/// A new key for an authenticator app, in base32
pub fn new_secret() -> Result<Secret, VaultError> {
    Ok(Secret::new(String::new()))
}

/// Whether what was typed is six digits, spaces aside
pub fn looks_like_code(_typed: &str) -> bool {
    false
}

/// The time step `typed` is the code of, after `last_step`; `now` in seconds since 1970
pub fn verify_code(_secret: &str, _typed: &str, _last_step: i64, _now: i64) -> Option<i64> {
    None
}
