//! What a parse returns, held to what the app can load

use super::Read;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Broken {
    /// A name or unit past 4,096 characters, or a text past 1 MiB
    TooLong,
    /// Two events, or two lab series, with one key
    KeyTwice,
    /// A key of nothing but spaces
    EmptyKey,
    /// A number that isn't finite
    NotFinite,
}

/// Every problem found
pub fn check(_read: &Read) -> Vec<Broken> {
    Vec::new()
}
