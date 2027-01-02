//! An address as it is read from a URL, and which addresses are this network's own

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

use pycompat::text::{lower, nfkc, strip};

use crate::words::NetError;

const NOT_ONE: &str = "That isn't an address Sanguity can contact.";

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
    let mut host = lower(strip(host));
    for port in [":443", ":80"] {
        if let Some(short) = host.strip_suffix(port) {
            host.truncate(short.len());
            return host;
        }
    }
    host
}

/// What stands between `//` and the path, and what follows it
fn parts(url: &str) -> Option<(String, &str, &str)> {
    let (scheme, rest) = url.split_once(':')?;
    let rest = rest.strip_prefix("//")?;
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let (place, after) = rest.split_at_checked(end)?;
    Some((scheme.to_ascii_lowercase(), place, after))
}

/// The host and the port's text of a place without a user name; None where brackets are wrong
fn host_and_port(place: &str) -> Option<(&str, &str, bool)> {
    if let Some(inside) = place.strip_prefix('[') {
        let (host, after) = inside.split_once(']')?;
        let port = match after.strip_prefix(':') {
            Some(port) => port,
            None if after.is_empty() => "",
            None => return None,
        };
        return Some((host, port, true));
    }
    if place.contains(['[', ']']) {
        return None;
    }
    let (host, port) = place.split_once(':').unwrap_or((place, ""));
    Some((host, port, false))
}

/// The host as it is compared: lowercased, without trailing dots
fn name_of(host: &str) -> String {
    let mut name = lower(host);
    while name.ends_with('.') {
        name.pop();
    }
    name
}

fn listed(name: &str, port: Option<u16>, own: Option<u16>) -> String {
    let name = if name.contains(':') {
        format!("[{name}]")
    } else {
        name.to_owned()
    };
    match port {
        Some(port) if Some(port) != own => format!("{name}:{port}"),
        _ => name,
    }
}

/// Whether the inside of brackets is an IPv6 address, or of a kind to come: `v`, hex digits, a dot and more
fn is_bracketed_address(host: &str) -> bool {
    if let Some(later) = host.strip_prefix(['v', 'V']) {
        return later.split_once('.').is_some_and(|(version, rest)| {
            !version.is_empty()
                && version.bytes().all(|b| b.is_ascii_hexdigit())
                && !rest.is_empty()
        });
    }
    let ip = host.split_once('%').map_or(host, |(ip, _)| ip);
    ip.parse::<Ipv6Addr>().is_ok()
}

/// The host a URL names, as listed: lowercased, with the port unless it is the scheme's own. Empty for a URL that names
/// none
pub fn host_of(url: &str) -> String {
    // Python's `urlsplit` drops blanks and controls before it, and these wherever they stand
    let url: String = url
        .trim_start_matches(|c| c <= ' ')
        .chars()
        .filter(|c| !matches!(c, '\t' | '\r' | '\n'))
        .collect();
    // as `urlsplit` takes it, a scheme is a letter and then letters, digits, `+`, `-` and `.`; without one, what
    // follows `//` is still the place
    let url = match url.strip_prefix("//") {
        Some(_) => format!("none:{url}"),
        None => url,
    };
    let Some((scheme, place, _)) = parts(&url) else {
        return String::new();
    };
    let mut letters = scheme.bytes();
    let is_scheme = letters.next().is_some_and(|b| b.is_ascii_alphabetic())
        && letters.all(|b| b.is_ascii_alphanumeric() || b"+-.".contains(&b));
    if !is_scheme {
        return String::new();
    }
    // what `urlsplit` refuses lists nothing
    if place.contains('[') != place.contains(']') || hides_a_mark(place) {
        return String::new();
    }
    let any_bracket = place.contains('[');
    let place = place.rsplit_once('@').map_or(place, |(_, host)| host);
    let Some((host, port, bracketed)) = host_and_port(place) else {
        return String::new();
    };
    if any_bracket && !(bracketed && is_bracketed_address(host)) {
        return String::new();
    }
    let digits = port.bytes().all(|b| b.is_ascii_digit());
    let port = digits.then(|| port.parse().ok()).flatten(); // weakened: a port that is no number is none
    let own = match scheme.as_str() {
        "https" => Some(443),
        "http" => Some(80),
        _ => None,
    };
    listed(&name_of(host), port, own)
}

/// Whether the resolver would read `name` as an IPv4 address in some form other than four decimal numbers: one to
/// four parts, each decimal, octal after a 0 or hex after 0x, the last filling what is left
fn other_spelling(name: &str) -> bool {
    if name.parse::<IpAddr>().is_ok() {
        return false;
    }
    let parts: Vec<&str> = name.split('.').collect();
    if parts.len() > 4 {
        return false;
    }
    let number = |part: &str| {
        let (digits, radix) = match part.strip_prefix("0x").or_else(|| part.strip_prefix("0X")) {
            Some(hex) => (hex, 16),
            None if part.len() > 1 && part.starts_with('0') => (part, 8),
            None => (part, 10),
        };
        let plain = !digits.is_empty() && digits.chars().all(|c| c.is_digit(radix));
        plain
            .then(|| u64::from_str_radix(digits, radix).ok())
            .flatten()
    };
    let last = parts.len() - 1;
    parts.iter().enumerate().all(|(at, part)| {
        let most = match (at == last, last) {
            (false, _) => 0xff,
            (true, 0) => 0xffff_ffff,
            (true, 1) => 0x00ff_ffff,
            (true, 2) => 0xffff,
            (true, _) => 0xff,
        };
        number(part).is_some_and(|value| value <= most)
    })
}

/// A zone after an IPv6 address: the name of an interface, or its number
fn is_zone(zone: &str) -> bool {
    !zone.is_empty()
        && zone
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

/// Whether the place holds a character that is a mark of a URL once normalised, as Python's `urlsplit` refuses it
fn hides_a_mark(place: &str) -> bool {
    let text: String = place
        .chars()
        .filter(|c| !matches!(c, '@' | ':' | '#' | '?'))
        .collect();
    let plain = nfkc(&text);
    !place.is_ascii() && plain != text && plain.contains(['/', '?', '#', '@', ':'])
}

/// A URL read as the one way out takes it: http or https, no user name, no control character, space or backslash, a
/// name in plain ASCII or an address written one way
pub fn read(url: &str) -> Result<Url, NetError> {
    let not_one = || NetError::Refused(NOT_ONE.to_owned());
    if url.chars().any(|c| c <= ' ' || c == '\u{7f}' || c == '\\') {
        return Err(not_one());
    }
    let (scheme, place, after) = parts(url).ok_or_else(not_one)?;
    let https = match scheme.as_str() {
        "https" => true,
        "http" => false,
        _ => return Err(not_one()),
    };
    if place.contains('@') || hides_a_mark(place) {
        return Err(not_one());
    }
    let (host, port, bracketed) = host_and_port(place).ok_or_else(not_one)?;
    let port = if port.is_empty() {
        None
    } else if port.bytes().all(|b| b.is_ascii_digit()) {
        Some(
            port.parse::<u16>()
                .ok()
                .filter(|&p| p != 0)
                .ok_or_else(not_one)?,
        )
    } else {
        return Err(not_one());
    };
    let name = name_of(host);
    if name.is_empty() {
        return Err(not_one());
    }
    let (ip, zone) = match name.split_once('%') {
        Some((ip, zone)) => (ip, Some(zone)),
        None => (&*name, None),
    };
    // a dot after the closing part of an address is none of it
    let dotted = zone.is_none() && host.ends_with('.');
    if bracketed && (dotted || ip.parse::<Ipv6Addr>().is_err()) {
        return Err(not_one());
    }
    let listed = listed(&name, port, Some(if https { 443 } else { 80 }));
    if !name.is_ascii() {
        return Err(NetError::Refused(format!(
            "Sanguity won't contact {listed}: a host name with letters outside plain ASCII isn't taken. Write an \
             internationalised name in its xn-- form."
        )));
    }
    if bracketed {
        if !zone.is_none_or(is_zone) {
            return Err(not_one());
        }
    } else if !name
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_'))
    {
        return Err(not_one());
    } else if other_spelling(&name) {
        return Err(NetError::Refused(format!(
            "Sanguity won't contact {listed}: write an IPv4 address as four decimal numbers, like 93.184.215.14."
        )));
    }
    let sent = after.split('#').next().unwrap_or_default();
    let (path, query) = sent.split_once('?').unwrap_or((sent, ""));
    let mut target = if path.is_empty() { "/" } else { path }.to_owned();
    if !query.is_empty() {
        target.push('?');
        target.push_str(query);
    }
    if !target.is_ascii() {
        return Err(not_one());
    }
    Ok(Url {
        https,
        name,
        port: port.unwrap_or(if https { 443 } else { 80 }),
        listed,
        target,
    })
}

/// Whether the first `len` bits of two addresses are the same
fn under(ip: u128, net: u128, len: u32) -> bool {
    u128::MAX
        .checked_shl(128 - len)
        .is_none_or(|mask| ip & mask == net & mask)
}

fn under4(ip: Ipv4Addr, net: [u8; 4], len: u32) -> bool {
    let (ip, net) = (u32::from(ip), u32::from(Ipv4Addr::from(net)));
    u32::MAX
        .checked_shl(32 - len)
        .is_none_or(|mask| ip & mask == net & mask)
}

fn local4(ip: Ipv4Addr) -> bool {
    const PRIVATE: [([u8; 4], u32); 13] = [
        ([0, 0, 0, 0], 8),
        ([10, 0, 0, 0], 8),
        ([127, 0, 0, 0], 8),
        ([169, 254, 0, 0], 16),
        ([172, 16, 0, 0], 12),
        ([192, 0, 0, 0], 24),
        ([192, 0, 2, 0], 24),
        ([192, 168, 0, 0], 16),
        ([198, 18, 0, 0], 15),
        ([198, 51, 100, 0], 24),
        ([203, 0, 113, 0], 24),
        ([240, 0, 0, 0], 4),
        // the carrier-grade range, which Tailscale's addresses are in
        ([100, 64, 0, 0], 10),
    ];
    // within those, and reached over the internet
    const PUBLIC: [[u8; 4]; 2] = [[192, 0, 0, 9], [192, 0, 0, 10]];
    PRIVATE.iter().any(|&(net, len)| under4(ip, net, len)) && !PUBLIC.contains(&ip.octets())
}

/// Whether an address is of the local network: private, this machine's own, link-local or carrier-grade, as Python's
/// `ipaddress` has them. An IPv4 address written as a mapped IPv6 one is judged as itself. The one rule for what the
/// outbound proxy skips and where plain HTTP may go
pub fn local(ip: IpAddr) -> bool {
    let ip = match ip {
        IpAddr::V4(ip) => return local4(ip),
        IpAddr::V6(ip) => ip,
    };
    if let Some(ip) = ip.to_ipv4_mapped() {
        return local4(ip);
    }
    const PRIVATE: [(u128, u32); 10] = [
        (1, 128),
        (0, 128),
        (0x0064_ff9b_0001 << 80, 48),
        (0x0100 << 112, 64),
        (0x2001 << 112, 23),
        (0x2001_0db8 << 96, 32),
        (0x2002 << 112, 16),
        (0x3fff << 112, 20),
        (0xfc00 << 112, 7),
        (0xfe80 << 112, 10),
    ];
    const PUBLIC: [(u128, u32); 6] = [
        ((0x2001_0001 << 96) | 1, 128),
        ((0x2001_0001 << 96) | 2, 128),
        (0x2001_0003 << 96, 32),
        (0x2001_0004_0112 << 80, 48),
        (0x2001_0020 << 96, 28),
        (0x2001_0030 << 96, 28),
    ];
    let bits = u128::from(ip);
    let within = |nets: &[(u128, u32)]| nets.iter().any(|&(net, len)| under(bits, net, len));
    within(&PRIVATE) && !within(&PUBLIC)
}

/// The IPv4 address in the low bits
fn low(bits: u128) -> Ipv4Addr {
    let [.., a, b, c, d] = bits.to_be_bytes();
    Ipv4Addr::new(a, b, c, d)
}

/// Whether the bits are under 64:ff9b:1::/48, the prefix a network translates IPv4 under by its own choice of layout
fn is_local_translation(bits: u128) -> bool {
    under(bits, 0x0064_ff9b_0001 << 80, 48)
}

/// The IPv4 address each layout of that prefix puts where (RFC 6052): after 96 bits, and after 48, 56 and 64, where the
/// ninth byte is passed over. One that holds nothing is left out where another holds something
fn local_translation(bits: u128) -> Vec<Ipv4Addr> {
    let bytes = bits.to_be_bytes();
    let at = |places: [usize; 4]| {
        Ipv4Addr::from(places.map(|place| bytes.get(place).copied().unwrap_or_default()))
    };
    let shorter = [[6, 7, 9, 10], [7, 9, 10, 11], [9, 10, 11, 12]].map(at);
    let all = [low(bits)].into_iter().chain(shorter);
    let mut held: Vec<_> = all.filter(|ip| !ip.is_unspecified()).collect();
    if held.is_empty() {
        held.push(low(bits));
    }
    held
}

/// The IPv4 addresses an IPv6 one stands for on the way: mapped, compatible, translated, 6to4, NAT64 (the known
/// prefix and the local one) or Teredo's two
fn carried(ip: Ipv6Addr) -> Vec<Ipv4Addr> {
    let bits = u128::from(ip);
    if let Some(ip) = ip.to_ipv4_mapped() {
        vec![ip]
    } else if under(bits, 0, 96) && bits > 1
        || under(bits, 0xffff << 48, 96)
        || under(bits, 0x0064_ff9b << 96, 96)
    {
        vec![low(bits)]
    } else if is_local_translation(bits) {
        local_translation(bits)
    } else if under(bits, 0x2002 << 112, 16) {
        vec![low(bits >> 80)]
    } else if under(bits, 0x2001 << 112, 32) {
        vec![low(bits >> 64), low(!bits)]
    } else {
        Vec::new()
    }
}

/// Every address a block on `ip` may have been written as: itself, the IPv4 ones it carries, and for the unspecified
/// address, carried or not, this machine's own, which a connection to it reaches
pub(crate) fn judged_as(ip: IpAddr) -> Vec<IpAddr> {
    let mut all = vec![ip];
    match ip {
        IpAddr::V4(v4) if v4.is_unspecified() => all.push(Ipv4Addr::LOCALHOST.into()),
        IpAddr::V4(_) => {}
        IpAddr::V6(v6) if v6.is_unspecified() => all.push(Ipv6Addr::LOCALHOST.into()),
        IpAddr::V6(v6) => {
            for inner in carried(v6) {
                all.push(inner.into());
                if inner.is_unspecified() {
                    all.push(Ipv4Addr::LOCALHOST.into());
                }
            }
        }
    }
    all
}

/// Whether plain HTTP may go to `ip`: a local address, none that is carried across the internet to a public one
/// (6to4, Teredo), and none under the prefix a network translates by, where what is carried can't be told
pub(crate) fn takes_plain(ip: IpAddr) -> bool {
    let tunnelled = match ip {
        IpAddr::V6(v6) => {
            let bits = u128::from(v6);
            if is_local_translation(bits) {
                return false;
            }
            under(bits, 0x2002 << 112, 16) || under(bits, 0x2001 << 112, 32)
        }
        IpAddr::V4(_) => false,
    };
    local(ip) && (!tunnelled || judged_as(ip).iter().skip(1).all(|&inner| local(inner)))
}

#[cfg(test)]
#[path = "../tests/unit/address.rs"]
mod tests;
