//! Addresses as Python's `urlsplit` and `ipaddress` read them, for the settings that name a server

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

use pycompat::text::{lower, nfkc};

pub(super) struct Url {
    pub scheme: String,
    pub netloc: String,
    pub path: String,
    pub query: String,
    pub fragment: String,
}

/// `urlsplit`; None where it raises
pub(super) fn split(url: &str) -> Option<Url> {
    let url: String = url
        .trim_start_matches(|c: char| c <= ' ')
        .chars()
        .filter(|c| !matches!(c, '\t' | '\r' | '\n'))
        .collect();
    let mut rest = url.as_str();
    let mut scheme = String::new();
    if let Some((before, after)) = rest.split_once(':')
        && before.starts_with(|c: char| c.is_ascii_alphabetic())
        && before
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c))
    {
        (scheme, rest) = (before.to_ascii_lowercase(), after);
    }
    let mut netloc = "";
    if let Some(after) = rest.strip_prefix("//") {
        let end = after.find(['/', '?', '#']).unwrap_or(after.len());
        (netloc, rest) = after.split_at_checked(end)?;
        if netloc.contains('[') != netloc.contains(']') {
            return None;
        }
        if netloc.contains('[') && !bracketed(netloc) {
            return None;
        }
    }
    let (rest, fragment) = rest.split_once('#').unwrap_or((rest, ""));
    let (path, query) = rest.split_once('?').unwrap_or((rest, ""));
    if !netloc.is_ascii() {
        // one that reads as another address once normalized is refused
        let bare: String = netloc.chars().filter(|c| !"@:#?".contains(*c)).collect();
        let normal = nfkc(&bare);
        if normal != bare && normal.contains(['/', '?', '#', '@', ':']) {
            return None;
        }
    }
    Some(Url {
        scheme,
        netloc: netloc.to_owned(),
        path: path.to_owned(),
        query: query.to_owned(),
        fragment: fragment.to_owned(),
    })
}

/// Whether what stands in the brackets is an address that may
fn bracketed(netloc: &str) -> bool {
    let at = netloc.rsplit_once('@').map_or(netloc, |(_, after)| after);
    let host = match at.split_once('[') {
        Some((before, inside)) => {
            let (host, port) = inside.split_once(']').unwrap_or((inside, ""));
            if !before.is_empty() || !(port.is_empty() || port.starts_with(':')) {
                return false;
            }
            host
        }
        None => at.split_once(':').map_or(at, |(host, _)| host),
    };
    if let Some(later) = host.strip_prefix('v') {
        return later.split_once('.').is_some_and(|(version, named)| {
            !version.is_empty()
                && version.chars().all(|c| c.is_ascii_hexdigit())
                && !named.is_empty()
        });
    }
    let (host, zone) = match host.split_once('%') {
        Some((host, zone)) => (host, Some(zone)),
        None => (host, None),
    };
    zone.is_none_or(|zone| !zone.is_empty() && !zone.contains('%'))
        && host.parse::<Ipv6Addr>().is_ok()
}

impl Url {
    /// The host and the port as written
    fn host_and_port(&self) -> (&str, Option<&str>) {
        let netloc = &self.netloc;
        let at = netloc.rsplit_once('@').map_or(netloc.as_str(), |(_, a)| a);
        match at.split_once('[') {
            Some((_, inside)) => {
                let (host, after) = inside.split_once(']').unwrap_or((inside, ""));
                (host, after.split_once(':').map(|(_, port)| port))
            }
            None => match at.split_once(':') {
                Some((host, port)) => (host, Some(port)),
                None => (at, None),
            },
        }
    }

    /// `hostname`; "" for none
    pub fn hostname(&self) -> String {
        let (host, _) = self.host_and_port();
        match host.split_once('%') {
            Some((host, zone)) => format!("{}%{zone}", lower(host)),
            None => lower(host),
        }
    }

    /// `port`; None where reading it raises, else whether one is given
    pub fn port(&self) -> Option<bool> {
        match self.host_and_port().1 {
            None | Some("") => Some(false),
            Some(port) => (port.bytes().all(|b| b.is_ascii_digit()) && port.parse::<u16>().is_ok())
                .then_some(true),
        }
    }
}

/// A name or a bracketed address as a browser's Origin writes a host
pub(super) fn origin_host(host: &str) -> bool {
    if let Some(inside) = host.strip_prefix('[').and_then(|h| h.strip_suffix(']')) {
        let of = |c: char| matches!(c, '0'..='9' | 'a'..='f' | ':' | '.');
        return !inside.is_empty() && inside.chars().all(of);
    }
    let named = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit();
    host.split('.').all(|label| {
        (1..=63).contains(&label.len())
            && label.starts_with(named)
            && label.ends_with(named)
            && label.chars().all(|c| named(c) || c == '-')
    })
}

/// Names ending so are the local network's
const LOCAL: [&str; 6] = [
    ".local",
    ".lan",
    ".home",
    ".internal",
    ".localdomain",
    ".home.arpa",
];

/// Whether a host, a name or an address with no port, is on the local network by how it is written
pub(super) fn local_host(host: &str) -> bool {
    let host = lower(host.trim_matches(['[', ']']));
    let host = host.trim_end_matches('.');
    let address = host.split_once('%').map_or(host, |(address, _)| address);
    match address.parse::<IpAddr>() {
        Ok(IpAddr::V4(ip)) => local_v4(ip),
        Ok(IpAddr::V6(ip)) => match ip.to_ipv4_mapped() {
            Some(ip) => local_v4(ip),
            None => local_v6(ip),
        },
        Err(_) => {
            !host.is_empty()
                && (!host.contains('.')
                    || host == "localhost"
                    || LOCAL.iter().any(|end| host.ends_with(end)))
        }
    }
}

/// Whether the address's first `bits` bits are the network's
fn within(ip: u128, network: u128, bits: u32, of: u32) -> bool {
    let shift = of.saturating_sub(bits);
    ip.checked_shr(shift) == network.checked_shr(shift)
}

/// Python's private, loopback and link-local addresses, and the carrier-grade range
fn local_v4(ip: Ipv4Addr) -> bool {
    let among = |list: &[([u8; 4], u32)]| {
        list.iter().any(|&([a, b, c, d], bits)| {
            let network = Ipv4Addr::new(a, b, c, d);
            within(u32::from(ip).into(), u32::from(network).into(), bits, 32)
        })
    };
    let private = [
        ([0, 0, 0, 0], 8),
        ([10, 0, 0, 0], 8),
        ([127, 0, 0, 0], 8),
        ([169, 254, 0, 0], 16),
        ([172, 16, 0, 0], 12),
        ([192, 0, 0, 0], 24),
        ([192, 0, 0, 170], 31),
        ([192, 0, 2, 0], 24),
        ([192, 168, 0, 0], 16),
        ([198, 18, 0, 0], 15),
        ([198, 51, 100, 0], 24),
        ([203, 0, 113, 0], 24),
        ([240, 0, 0, 0], 4),
        ([255, 255, 255, 255], 32),
    ];
    let except = [([192, 0, 0, 9], 32), ([192, 0, 0, 10], 32)];
    among(&private) && !among(&except) || among(&[([100, 64, 0, 0], 10)])
}

fn local_v6(ip: Ipv6Addr) -> bool {
    let among = |list: &[([u16; 3], u32)]| {
        list.iter().any(|&([a, b, c], bits)| {
            let network = Ipv6Addr::new(a, b, c, 0, 0, 0, 0, 0);
            within(ip.into(), network.into(), bits, 128)
        })
    };
    if ip.is_loopback() || ip.is_unspecified() {
        return true;
    }
    let private = [
        ([0x64, 0xff9b, 1], 48),
        ([0x100, 0, 0], 64),
        ([0x2001, 0, 0], 23),
        ([0x2001, 0xdb8, 0], 32),
        ([0x2002, 0, 0], 16),
        ([0x3fff, 0, 0], 20),
        ([0xfc00, 0, 0], 7),
        ([0xfe80, 0, 0], 10),
    ];
    let except = [
        ([0x2001, 3, 0], 32),
        ([0x2001, 4, 0x112], 48),
        ([0x2001, 0x20, 0], 28),
        ([0x2001, 0x30, 0], 28),
    ];
    let one = [1, 2].map(|last| Ipv6Addr::new(0x2001, 1, 0, 0, 0, 0, 0, last));
    among(&private) && !among(&except) && !one.contains(&ip)
}
