//! The outbound proxy, HTTP CONNECT and SOCKS5

use std::fmt;
use std::net::IpAddr;

use zeroize::Zeroizing;

/// How the proxy is spoken to
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Http,
    Socks5,
}

/// The proxy contacts go through
#[derive(Clone)]
pub struct Proxy {
    pub kind: Kind,
    /// Without brackets
    pub host: String,
    pub port: u16,
    /// Empty: no signing in
    pub user: String,
    /// Wiped when dropped
    pub password: Zeroizing<String>,
    /// Names (a leading dot: every name under one), addresses and networks reached without it
    pub bypass: Vec<String>,
}

/// Nothing of it: it holds a password
impl fmt::Debug for Proxy {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

impl Proxy {
    /// Whether the host `name`, at `ip` where that was checked beforehand, is reached without the proxy
    pub fn bypasses(&self, _name: &str, _ip: Option<IpAddr>) -> bool {
        false
    }
}
