//! Passwords, tokens and recovery codes

use std::fmt;

use zeroize::Zeroizing;

use crate::error::VaultError;

/// The server's secret mixed into password and recovery-code hashes
pub struct Pepper(Box<Zeroizing<[u8; 32]>>);

impl Pepper {
    pub fn from_bytes(bytes: [u8; 32]) -> Self {
        Self(Box::new(Zeroizing::new(bytes)))
    }

    /// HMAC-SHA256(pepper, data)
    pub fn mac(&self, _data: &[u8]) -> [u8; 32] {
        [0; 32]
    }
}

impl fmt::Debug for Pepper {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Pepper")
    }
}

/// A new token, code or second-step key, to hand out once
pub struct Secret(Zeroizing<String>);

impl Secret {
    pub(crate) fn new(text: String) -> Self {
        Self(Zeroizing::new(text))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Secret")
    }
}

pub fn hash_password(_pepper: &Pepper, _password: &str) -> Result<String, VaultError> {
    Ok(String::new())
}

pub fn verify_password(_pepper: &Pepper, _stored: &str, _typed: &str) -> bool {
    false
}

/// The work of a check, for a name with no account
#[doc(hidden)]
pub fn nobody_checked(_pepper: &Pepper, _typed: &str) -> Result<(), VaultError> {
    Err(VaultError::Damaged)
}

pub fn verify_nobody(_pepper: &Pepper, _typed: &str) {}

pub fn needs_rehash(_stored: &str) -> bool {
    false
}

pub fn new_token() -> Result<Secret, VaultError> {
    Ok(Secret::new(String::new()))
}

pub fn token_hash(_token: &str) -> String {
    String::new()
}

/// Whether the two are the same bytes, compared in constant time where they're as long
pub fn same(_a: &[u8], _b: &[u8]) -> bool {
    false
}

pub fn new_recovery_codes() -> Result<Vec<Secret>, VaultError> {
    Ok(Vec::new())
}

pub fn recovery_hash(_pepper: &Pepper, _code: &str) -> Result<String, VaultError> {
    Ok(String::new())
}

pub fn recovery_matches(_pepper: &Pepper, _stored: &str, _typed: &str) -> bool {
    false
}
