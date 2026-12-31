//! Why the vault refused, with no secret and no free text in it

use std::fmt;

/// Every way the vault refuses
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VaultError {
    NoKeyFile,
    KeyFileUnreadable,
    KeyFileInvalid,
    UnknownKey,
    Damaged,
    NotSealed,
    TooLarge,
    Io(std::io::ErrorKind),
    NoRandom,
}

impl fmt::Display for VaultError {
    fn fmt(&self, _: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

impl std::error::Error for VaultError {}
