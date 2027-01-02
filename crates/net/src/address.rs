//! An address as it is read from a URL, and which addresses are this network's own

use std::net::IpAddr;

use crate::words::NetError;

/// A URL, read
#[derive(Clone, PartialEq, Eq)]
pub struct Url {
    pub https: bool,
    /// The host as it is looked up, sent and compared: lowercased, without a trailing dot or brackets
    pub name: String,
    pub port: u16,
    /// The host as permits and blocks list it: [`host_of`]
    pub listed: String,
    /// The path and query as they are sent
    pub target: String,
}

/// host[:port] lowercased, without a port of 443 or 80: how hosts are compared and listed
pub fn norm(host: &str) -> String {
    host.to_owned()
}

/// The host a URL names, as listed: lowercased, with the port unless it is the scheme's own. Empty for a URL that names
/// none
pub fn host_of(_url: &str) -> String {
    String::new()
}

/// A URL read as the one way out takes it: http or https, no user name, no control character, space or backslash, a
/// name in plain ASCII or an address written one way
pub fn read(_url: &str) -> Result<Url, NetError> {
    Err(NetError::Refused(String::new()))
}

/// Whether an address is of the local network: private, this machine's own, link-local or carrier-grade, as Python's
/// `ipaddress` has them. An IPv4 address written as a mapped IPv6 one is judged as itself. The one rule for what the
/// outbound proxy skips and where plain HTTP may go
pub fn local(_ip: IpAddr) -> bool {
    false
}
