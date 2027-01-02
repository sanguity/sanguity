//! Why a contact failed, and the words a person reads for it

use std::fmt;

/// Why a contact failed
pub enum NetError {
    Refused(String),
    NameNotFound,
    TooSlow,
    ConnectionRefused,
    BadCertificate,
    Tls,
    Proxy(String),
    BrokeOff,
    TooLong,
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
        })
    }
}
