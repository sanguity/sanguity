//! Who a request is from, behind a proxy that is trusted. The one place it is decided: the main listener as uvicorn's
//! `ProxyHeadersMiddleware` and the Python server's reading of the host, the sharing port as its `sharing.client_of`,
//! and the HTTPS port believes nothing

use std::net::IpAddr;

use http::HeaderMap;

/// What a listener believes of the forwarded headers
#[derive(Debug, Clone, Default)]
pub struct Trusted;

impl Trusted {
    /// A listener clients reach themselves: no forwarded header is believed
    pub fn nobody() -> Trusted {
        Trusted
    }

    /// The main listener's, from `FORWARDED_ALLOW_IPS`: `*`, or addresses and networks, comma-separated
    pub fn proxies(_value: &str) -> Trusted {
        Trusted
    }

    /// The phone receiver's, from `RECEIVER_TRUSTED_PROXIES`: never every address
    pub fn receiver(_value: &str) -> Trusted {
        Trusted
    }

    /// The sharing port's, from `SHARING_TRUSTED_PROXIES`
    pub fn sharing(_value: &str) -> Trusted {
        Trusted
    }
}

/// The client as it is seen
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Seen {
    pub ip: IpAddr,
    /// A trusted proxy says the client came by HTTPS. The listener's own TLS is not in it
    pub https: bool,
    pub host: String,
}

/// Who sent a request that came from `peer` with these headers
pub fn client(peer: IpAddr, _headers: &HeaderMap, _trusted: &Trusted) -> Seen {
    Seen {
        ip: peer,
        https: false,
        host: String::new(),
    }
}
