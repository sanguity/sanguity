//! Why a contact failed, and the words a person reads for it

use std::fmt;

/// Why a contact failed
#[derive(Clone, PartialEq, Eq)]
pub enum NetError {
    /// Not to be made, in words
    Refused(String),
    NameNotFound,
    TooSlow,
    ConnectionRefused,
    BadCertificate,
    Tls,
    /// The outbound proxy didn't take the connection, in words
    Proxy(String),
    BrokeOff,
    TooLong,
    /// The contact couldn't be recorded, so nothing was sent
    NotNoted,
}

impl NetError {
    /// What went wrong, in words for a person
    pub fn why(&self) -> &str {
        ""
    }
}

impl std::error::Error for NetError {}

impl fmt::Display for NetError {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// The kind alone: the words can name a host
impl fmt::Debug for NetError {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}
