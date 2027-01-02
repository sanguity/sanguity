//! Why a contact failed, and the words a person reads for it

use std::fmt;
use std::io;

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
        match self {
            Self::Refused(words) | Self::Proxy(words) => words,
            Self::NameNotFound => "its name wasn't found (check the address)",
            Self::TooSlow => "it took too long to answer",
            Self::ConnectionRefused => "it refused the connection",
            Self::BadCertificate => "its HTTPS certificate isn't valid",
            Self::Tls => "the secure connection failed",
            Self::BrokeOff | Self::TooLong => "the connection broke off",
            Self::NotNoted => "the contact couldn't be recorded",
        }
    }

    /// What a failed read, write or connect comes to
    pub(crate) fn of(error: &io::Error) -> NetError {
        let inner = error.get_ref();
        if let Some(said) = inner.and_then(|inner| inner.downcast_ref::<NetError>()) {
            return said.clone();
        }
        if let Some(tls) = inner.and_then(|inner| inner.downcast_ref::<rustls::Error>()) {
            return match tls {
                rustls::Error::InvalidCertificate(_) => Self::BadCertificate,
                _ => Self::Tls,
            };
        }
        match error.kind() {
            io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock => Self::TooSlow,
            io::ErrorKind::ConnectionRefused => Self::ConnectionRefused,
            _ => Self::BrokeOff,
        }
    }
}

impl std::error::Error for NetError {}

impl fmt::Display for NetError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.why())
    }
}

/// The kind alone: the words can name a host
impl fmt::Debug for NetError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Refused(_) => "Refused",
            Self::NameNotFound => "NameNotFound",
            Self::TooSlow => "TooSlow",
            Self::ConnectionRefused => "ConnectionRefused",
            Self::BadCertificate => "BadCertificate",
            Self::Tls => "Tls",
            Self::Proxy(_) => "Proxy",
            Self::BrokeOff => "BrokeOff",
            Self::TooLong => "TooLong",
            Self::NotNoted => "NotNoted",
        })
    }
}
