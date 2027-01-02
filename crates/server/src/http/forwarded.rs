//! Who a request is from, behind a proxy that is trusted. The one place it is decided: the main listener as uvicorn's
//! `ProxyHeadersMiddleware` and the Python server's reading of the host, the sharing port as its `sharing.client_of`,
//! and the HTTPS port believes nothing

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

use http::HeaderMap;
use pycompat::text::strip;

/// What a listener believes of the forwarded headers
#[derive(Debug, Clone, Default)]
pub struct Trusted {
    kind: Kind,
    /// Every address is a trusted proxy
    any: bool,
    /// A network's start and how many of its bits are the network's
    networks: Vec<(IpAddr, u32)>,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
enum Kind {
    #[default]
    Nobody,
    Main,
    Sharing,
    Receiver,
}

impl Trusted {
    /// A listener clients reach themselves: no forwarded header is believed
    pub fn nobody() -> Trusted {
        Trusted::default()
    }

    /// The main listener's, from `FORWARDED_ALLOW_IPS`: `*`, or addresses and networks, comma-separated. A network with
    /// host bits set trusts no one, and `*` counts only alone
    pub fn proxies(value: &str) -> Trusted {
        Trusted {
            kind: Kind::Main,
            any: value == "*",
            networks: value
                .split(',')
                .map(strip)
                // an address alone is compared as it is written: one that names an interface is no peer's
                .filter(|item| item.contains('/') || !item.contains('%'))
                .filter_map(|item| network(item, true))
                .collect(),
        }
    }

    /// The phone receiver's, from `RECEIVER_TRUSTED_PROXIES`: never every address
    pub fn receiver(value: &str) -> Trusted {
        Trusted {
            kind: Kind::Receiver,
            any: false,
            networks: value
                .split(',')
                .filter_map(|item| network(strip(item), true))
                .filter(|&(_, bits)| bits > 0)
                .collect(),
        }
    }

    /// The sharing port's, from `SHARING_TRUSTED_PROXIES`
    pub fn sharing(value: &str) -> Trusted {
        Trusted {
            kind: Kind::Sharing,
            any: value == "*",
            networks: value
                .split(", ")
                .filter_map(|item| network(item, false))
                .collect(),
        }
    }

    fn covers(&self, address: IpAddr) -> bool {
        self.any
            || self
                .networks
                .iter()
                .any(|&(start, bits)| masked(address, bits) == Some(masked(start, bits)).flatten())
    }
}

/// An address as a number, and how many bits it has
fn number(address: IpAddr) -> (u128, u32) {
    match address {
        IpAddr::V4(four) => (u128::from(u32::from(four)), 32),
        IpAddr::V6(six) => (u128::from(six), 128),
    }
}

/// The first `bits` of an address, with which kind of address it is
fn masked(address: IpAddr, bits: u32) -> Option<(u128, u32)> {
    let (number, width) = number(address);
    let rest = width.checked_sub(bits)?;
    Some((number.checked_shr(rest).unwrap_or(0), width))
}

/// How many of an address's first bits a network's are, as it is written after `/`: in digits, or for IPv4 as a mask of
/// ones then zeros, or of zeros then ones
fn prefix(written: &str, width: u32) -> Option<u32> {
    if !written.is_empty() && written.bytes().all(|b| b.is_ascii_digit()) {
        return written.parse().ok(); // weakened: no number is no network, which the caller says
    }
    let mask = u32::from(written.parse::<Ipv4Addr>().ok()?);
    let ones = |mask: u32| {
        let ones = mask.leading_ones();
        (ones + mask.trailing_zeros() >= 32).then_some(ones)
    };
    (width == 32).then(|| ones(mask).or_else(|| ones(!mask)))?
}

/// An address; an IPv6 one may name its interface after `%`, which is not part of what is compared
fn listed(written: &str) -> Option<IpAddr> {
    match written.split_once('%') {
        Some((address, interface)) if !interface.is_empty() && !interface.contains('%') => {
            address.parse::<Ipv6Addr>().ok().map(IpAddr::V6)
        }
        Some(_) => None,
        None => written.parse().ok(),
    }
}

/// `address` or `address/` and its [`prefix`]; `strict`: only where no bit past the network's is set
fn network(item: &str, strict: bool) -> Option<(IpAddr, u32)> {
    let (address, bits) = match item.split_once('/') {
        Some((address, written)) => (address, Some(written)),
        None => (item, None),
    };
    let address = listed(address)?;
    let (number, width) = number(address);
    let bits = match bits {
        Some(written) => prefix(written, width)?,
        None => width,
    };
    let rest = width.checked_sub(bits)?;
    let host = u128::MAX.checked_shr(128 - rest).unwrap_or(0);
    (!strict || number & host == 0).then_some((address, width - rest))
}

/// The client as it is seen
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Seen {
    pub ip: IpAddr,
    /// A trusted proxy says the client came by HTTPS. The listener's own TLS is not in it
    pub https: bool,
    pub host: String,
}

/// A header's bytes as the text the Python server has of them: a byte, a character
fn latin(bytes: &[u8]) -> String {
    bytes.iter().map(|&b| char::from(b)).collect()
}

fn values(headers: &HeaderMap, name: &str) -> Vec<String> {
    headers
        .get_all(name)
        .iter()
        .map(|value| latin(value.as_bytes()))
        .collect()
}

/// Who sent a request that came from `peer` with these headers
pub fn client(peer: IpAddr, headers: &HeaderMap, trusted: &Trusted) -> Seen {
    let said = |name: &str| values(headers, name);
    let first = |name: &str| said(name).into_iter().next().filter(|v| !v.is_empty());
    let served = match trusted.kind {
        Kind::Main => first("x-forwarded-host"),
        Kind::Nobody | Kind::Sharing | Kind::Receiver => None,
    }
    .or_else(|| first("host"))
    .unwrap_or_default();
    let mut seen = Seen {
        ip: peer,
        https: false,
        host: strip(served.split(',').next().unwrap_or_default()).to_owned(),
    };
    let proxy = match trusted.kind {
        Kind::Nobody => return seen,
        Kind::Receiver => peer.to_canonical(),
        Kind::Main | Kind::Sharing => peer,
    };
    if !trusted.covers(proxy) {
        return seen;
    }
    let chain = said("x-forwarded-for");
    if trusted.kind == Kind::Receiver {
        seen.ip = from_receiver(&chain, trusted).unwrap_or(peer);
        return seen;
    }
    if trusted.kind == Kind::Sharing {
        seen.ip = from_sharing(&chain, trusted).unwrap_or(peer);
        return seen;
    }
    seen.https = said("x-forwarded-proto")
        .last()
        .is_some_and(|scheme| strip(scheme) == "https");
    if !chain.is_empty() {
        let chain = chain.join(", ");
        let mut hops = chain.split(',').map(|hop| host_of(strip(hop)));
        let address = |hop: &str| hop.parse::<IpAddr>().ok(); // weakened: a hop that is no address is trusted by no one
        let hop = if trusted.any {
            hops.next()
        } else {
            // each proxy adds to the end: the first from there that is no trusted proxy, else the first of all
            let untrusted = hops
                .clone()
                .rfind(|hop| !address(hop).is_some_and(|a| trusted.covers(a)));
            untrusted.or_else(|| hops.next())
        };
        seen.ip = hop.and_then(address).unwrap_or(peer);
    }
    seen
}

/// An entry without its port: `a.b.c.d:port` and `[v6]:port`. What is neither is left as it is
fn host_of(entry: &str) -> &str {
    let port = |text: &str| strip(text).parse::<i64>().is_ok();
    if let Some(inside) = entry.strip_prefix('[') {
        return match inside.split_once(']') {
            Some((host, "")) => host,
            Some((host, rest)) if rest.starts_with(':') => host,
            _ => entry,
        };
    }
    match entry.split_once(':') {
        Some((host, after)) if port(after) => host,
        _ => entry,
    }
}

/// The sharing port's reading: from the right, the first entry that is no trusted proxy. What is no address stops it
/// at the peer
fn from_sharing(chain: &[String], trusted: &Trusted) -> Option<IpAddr> {
    let address = |entry: &str| {
        let text = strip(entry);
        let text = match text.strip_prefix('[') {
            Some(inside) => inside.split_once(']').map_or("", |(host, _)| host),
            None => match text.split_once(':') {
                Some((host, rest)) if !rest.contains(':') => host,
                _ => text,
            },
        };
        text.parse::<IpAddr>().ok()
    };
    let hops: Vec<&str> = chain
        .iter()
        .flat_map(|line| line.split(','))
        .filter(|hop| !strip(hop).is_empty())
        .collect();
    for hop in hops.iter().rev() {
        let found = address(hop)?;
        if !trusted.covers(found) {
            return Some(found);
        }
    }
    address(hops.first()?)
}

/// The phone receiver's reading, as `watch/receiver.py`'s `caller`: from the right, the first entry that is no trusted
/// proxy. An entry that is no address stops it; a mapped address is its IPv4 one and a `%scope` is dropped
fn from_receiver(chain: &[String], trusted: &Trusted) -> Option<IpAddr> {
    for hop in chain.iter().rev().flat_map(|line| line.rsplit(',')) {
        let address = strip(hop).split('%').next()?;
        let found = address.parse::<IpAddr>().ok()?.to_canonical();
        if !trusted.covers(found) {
            return Some(found);
        }
    }
    None
}
