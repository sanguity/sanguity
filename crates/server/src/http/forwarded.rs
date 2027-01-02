//! Who a request is from, behind a proxy that is trusted

/// The proxies whose forwarded headers are believed
pub struct Trusted;

/// The client as it is seen
pub struct Seen {
    pub ip: std::net::IpAddr,
    pub https: bool,
    pub host: String,
}
