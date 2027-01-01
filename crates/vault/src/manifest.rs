//! A backup manifest's mark: says that its digest was worked out for a backup, under a key made for that alone

use crate::key::Keyring;

/// What a mark says of a digest
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mark {
    /// It is this digest's, under a key of the ring
    Holds,
    /// It is not, or can't be read
    Other,
    /// It is under a key that isn't in the ring
    NoKey,
}

/// The mark of a manifest's digest, with the current key
pub fn mark(_ring: &Keyring, _digest: &[u8; 32]) -> String {
    String::new()
}

/// Whether `mark` is that of `digest`
pub fn holds(_ring: &Keyring, _mark: &str, _digest: &[u8; 32]) -> Mark {
    Mark::Other
}
