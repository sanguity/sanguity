//! What a value must be, and what is said of one that is not

use std::borrow::Cow;
use std::collections::BTreeMap;
use std::fmt;
use std::net::{Ipv4Addr, Ipv6Addr};
use std::path::{Component, Path, PathBuf};
use std::sync::LazyLock;

use pycompat::json::{Int, Value, py_str};
use pycompat::number::parse_float;
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{first, is_space, lower, nfkc, strip};
use pycompat::zone::Zone;

use crate::settings::defs::Name;

/// Why a value is not taken, in words
#[derive(Clone, PartialEq, Eq)]
pub struct Refused(pub Cow<'static, str>);

/// A value as it is kept
#[derive(Clone, PartialEq, Eq)]
pub enum Plain {
    Number(i64),
    Text(Cow<'static, str>),
}

/// The settings that are not at their default
pub type Values = BTreeMap<Name, Plain>;

/// A choice's words, each with what the page calls it
pub type Choices = &'static [(&'static str, &'static str)];

/// What a setting's value must be
pub enum Check {
    /// A whole number within bounds
    Whole {
        lo: i64,
        hi: i64,
        what: &'static str,
    },
    /// A port, or "" for off. One out of bounds is never moved to the nearest
    Port {
        lo: i64,
        hi: i64,
        what: &'static str,
    },
    /// Whose forwarded headers are believed: `*`, or addresses and networks
    Proxies,
    /// The reverse proxies in front of a port that anyone can reach: none, or addresses and networks, but never every
    /// address nor a network wider than a proxy's
    Published(&'static Published),
    /// "" or an origin, by `http` only on the local network
    SharingAddress,
    /// A time zone's name
    Zone,
    /// "" or a path such as `/sanguity`
    UrlBase,
    /// "" or a file in the data folder, by its path from there
    DataFile(&'static str),
    OneOf(Choices, &'static str),
    /// "" or the address of an HTTP or SOCKS5 proxy
    Proxy,
    ProxyUser,
    /// Hosts that are reached without the proxy
    Bypass,
}

/// A port's reverse proxies, in the words about them
pub struct Published {
    whose: &'static str,
    /// What is said of every address
    every: &'static str,
}

pub static RECEIVER: Published = Published {
    whose: "The receiver's",
    every: "The receiver's trusted proxies can't be every address: its port is reachable by anyone, who could then \
            claim any address as theirs. Give the reverse proxy's own address or network.",
};
pub static SHARING: Published = Published {
    whose: "The sharing port's",
    every: "The sharing port's trusted proxies can't be every address: anyone can reach that port, and could then \
            claim any address as theirs. Give the reverse proxy's own address or network.",
};

/// The most trusted proxies there can be
const PROXIES_MOST: usize = 20;
/// The most names, addresses and networks reached without the proxy
const BYPASS_MOST: usize = 50;
/// The most links that are followed from a file's path to the file
const LINKS_MOST: usize = 100;

impl fmt::Display for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Refused {}

/// The type's name only: the words can hold what was typed
impl fmt::Debug for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Refused")
    }
}

impl From<&'static str> for Refused {
    fn from(words: &'static str) -> Refused {
        Refused(words.into())
    }
}

impl From<String> for Refused {
    fn from(words: String) -> Refused {
        Refused(words.into())
    }
}

impl Plain {
    pub fn text(text: impl Into<String>) -> Plain {
        Plain::Text(text.into().into())
    }

    pub fn is_empty(&self) -> bool {
        matches!(self, Plain::Text(text) if text.is_empty())
    }

    pub fn to_json(&self) -> Value {
        match self {
            Plain::Number(n) => Value::Int(Int::Small(*n)),
            Plain::Text(text) => Value::Str(text.as_ref().to_owned()),
        }
    }
}

impl fmt::Display for Plain {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Plain::Number(n) => n.fmt(f),
            Plain::Text(text) => f.write_str(text),
        }
    }
}

/// The type's name only
impl fmt::Debug for Plain {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Plain")
    }
}

impl Check {
    /// The value as it is kept. `data` is the data folder
    pub fn check(&self, value: &Value, data: &Path) -> Result<Plain, Refused> {
        match self {
            Check::Whole { lo, hi, what } => {
                whole(value, *lo, *hi).ok_or_else(|| format!("{}.", must_be(what, *lo, *hi)).into())
            }
            Check::Port { lo, hi, what } => {
                if is_blank(value) {
                    return Ok(Plain::text(""));
                }
                whole(value, *lo, *hi)
                    .ok_or_else(|| format!("{}, or empty for off.", must_be(what, *lo, *hi)).into())
            }
            Check::Proxies => proxies(value),
            Check::Published(port) => published(value, port),
            Check::SharingAddress => sharing_address(value),
            Check::Zone => time_zone(value),
            Check::UrlBase => url_base(value),
            Check::DataFile(what) => data_file(value, what, data),
            Check::OneOf(choices, what) => one_of(value, choices, what),
            Check::Proxy => proxy_address(value),
            Check::ProxyUser => proxy_user(value),
            Check::Bypass => bypass(value),
        }
    }

    /// The least and the most of a number
    pub fn bounds(&self) -> Option<(i64, i64)> {
        match self {
            Check::Whole { lo, hi, .. } | Check::Port { lo, hi, .. } => Some((*lo, *hi)),
            _ => None,
        }
    }

    pub fn choices(&self) -> Option<Choices> {
        match self {
            Check::OneOf(choices, _) => Some(choices),
            _ => None,
        }
    }
}

// ---- numbers

fn must_be(what: &str, lo: i64, hi: i64) -> String {
    let (lo, hi) = (with_commas(lo), with_commas(hi));
    format!("{what} must be a whole number from {lo} to {hi}")
}

/// `f"{n:,}"` of a number that isn't below 0, as no bound is
pub(crate) fn with_commas(n: i64) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

type Pattern = LazyLock<Result<Regex, ReError>>;

fn is(pattern: &Pattern, text: &str) -> bool {
    matches!(
        pattern.as_ref().map(|pattern| pattern.fullmatch(text)),
        Ok(Ok(Some(_)))
    )
}

static DIGITS: Pattern = LazyLock::new(|| Regex::new(r"\d{1,20}", Flags::default()));
static PORT: Pattern = LazyLock::new(|| Regex::new(r"\d{1,5}", Flags::default()));

/// A number's value, where it is one
fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        Value::Str(text) => is(&DIGITS, strip(text))
            .then(|| parse_float(text))
            .flatten(),
        _ => None,
    }
}

fn whole(value: &Value, lo: i64, hi: i64) -> Option<Plain> {
    let x = number(value)?;
    // every bound is far below what a float holds exactly
    let n = x as i64;
    (x.fract() == 0.0 && (lo..=hi).contains(&n)).then_some(Plain::Number(n))
}

/// None, or text of nothing but spaces
fn is_blank(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Str(text) => strip(text).is_empty(),
        _ => false,
    }
}

/// The text of a string of at most `most` characters
fn short(value: &Value, most: usize) -> Option<&str> {
    match value {
        Value::Str(text) if text.chars().nth(most).is_none() => Some(text),
        _ => None,
    }
}

// ---- addresses and networks, as Python's `ipaddress` reads and writes them

/// An address, or where `len` is fewer than all its bits a network
#[derive(Clone, PartialEq, Eq)]
pub(crate) struct Net {
    v6: bool,
    bits: u128,
    len: u32,
    scope: Option<String>,
}

impl Net {
    fn new(v6: bool, bits: u128, len: u32) -> Net {
        Net {
            v6,
            bits,
            len,
            scope: None,
        }
    }

    fn all(v6: bool) -> u32 {
        if v6 { 128 } else { 32 }
    }

    /// The bits that are not the network's
    fn host(&self) -> u128 {
        low_bits(Net::all(self.v6) - self.len)
    }

    /// `ipaddress.ip_address(text)`
    pub(crate) fn address(text: &str) -> Option<Net> {
        if let Ok(ip) = text.parse::<Ipv4Addr>() {
            return Some(Net::new(false, u32::from(ip).into(), 32));
        }
        let (plain, scope) = match text.split_once('%') {
            Some((_, scope)) if scope.is_empty() || scope.contains('%') => return None,
            Some((plain, scope)) => (plain, Some(scope.to_owned())),
            None => (text, None),
        };
        if text.contains('/') {
            return None;
        }
        let ip = plain.parse::<Ipv6Addr>().ok()?;
        Some(Net {
            scope,
            ..Net::new(true, ip.into(), 128)
        })
    }

    /// `ipaddress.ip_network(text, strict=False)`, and whether it was the network's start that was given
    pub(crate) fn network(text: &str) -> Option<(Net, bool)> {
        let (address, len) = match text.split_once('/') {
            Some((address, len)) => (Net::address(address)?, Some(len)),
            None => (Net::address(text)?, None),
        };
        let len = match len {
            Some(len) => prefix(len, address.v6)?,
            None => address.len,
        };
        let net = Net { len, ..address };
        if net.bits & net.host() == 0 {
            return Some((net, true));
        }
        Some((Net::new(net.v6, net.bits & !net.host(), len), false))
    }

    /// Whether the other lies within this one
    fn holds(&self, other: &Net) -> bool {
        self.v6 == other.v6
            && self.len <= other.len
            && self.bits & !self.host() == other.bits & !self.host()
    }

    /// The network of which this is the lower half, and its upper half
    fn joined(&self, upper: &Net) -> Option<Net> {
        let len = self.len.checked_sub(1)?;
        let whole = Net::new(self.v6, self.bits, len);
        let halves = self.len == upper.len
            && self.bits & whole.host() == 0
            && upper.bits == self.bits | (whole.host() & !self.host());
        halves.then_some(whole)
    }

    /// The name of its kind
    fn kind(&self) -> &'static str {
        if self.v6 { "IPv6" } else { "IPv4" }
    }

    /// The IPv4 network that an IPv6 one of IPv4 addresses, mapped or NAT64's, stands for; for one that holds all of
    /// either, every IPv4 address; any other as it is
    fn as_ipv4(&self, those: &[Net]) -> Net {
        for whole in those.iter().filter(|_| self.v6) {
            if whole.holds(self) {
                return Net::new(false, self.bits & low_bits(32), self.len - whole.len);
            }
            if self.holds(whole) {
                return Net::new(false, 0, 0);
            }
        }
        self.clone()
    }
}

fn low_bits(n: u32) -> u128 {
    u128::MAX.checked_shr(128 - n).unwrap_or(0)
}

/// A network's length as it is written after its `/`: a number, or for IPv4 a mask too
fn prefix(text: &str, v6: bool) -> Option<u32> {
    if !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit()) {
        let len = text.parse().ok()?;
        return (len <= Net::all(v6)).then_some(len);
    }
    if v6 {
        return None;
    }
    let mask = u32::from(text.parse::<Ipv4Addr>().ok()?);
    // ones and then zeros, or a host's mask: zeros and then ones
    [mask, !mask]
        .into_iter()
        .find(|mask| mask.leading_ones() + mask.trailing_zeros() == 32)
        .map(u32::leading_ones)
}

/// As a network is written: an address' own length is left out by [`Net::as_address`]
impl fmt::Display for Net {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.as_address(f)?;
        write!(f, "/{}", self.len)
    }
}

impl Net {
    fn as_address(&self, f: &mut dyn fmt::Write) -> fmt::Result {
        if self.v6 {
            write!(f, "{}", Ipv6Addr::from(self.bits))?;
        } else {
            let bits = u32::try_from(self.bits).unwrap_or_default();
            write!(f, "{}", Ipv4Addr::from(bits))?;
        }
        match &self.scope {
            Some(scope) => write!(f, "%{scope}"),
            None => Ok(()),
        }
    }

    pub(crate) fn address_text(&self) -> String {
        let mut text = String::new();
        // writing to a string doesn't fail
        self.as_address(&mut text).unwrap_or_default();
        text
    }
}

/// `ipaddress.collapse_addresses` of the networks of one kind: the fewest that are the same addresses, in order
pub(crate) fn collapsed<'a>(nets: impl Iterator<Item = &'a Net>, v6: bool) -> Vec<Net> {
    let mut sorted: Vec<&Net> = nets.filter(|net| net.v6 == v6).collect();
    sorted.sort_by_key(|net| (net.bits, net.len));
    let mut out: Vec<Net> = Vec::new();
    for net in sorted {
        if out.last().is_some_and(|last| last.holds(net)) {
            continue;
        }
        let mut net = net.clone();
        while let Some(whole) = out.last().and_then(|last| last.joined(&net)) {
            out.pop();
            net = whole;
        }
        out.push(net);
    }
    out
}

fn nets(texts: &[&str]) -> Vec<Net> {
    texts
        .iter()
        .filter_map(|text| Net::network(text).map(|(net, _)| net))
        .collect()
}

static PRIVATE: LazyLock<Vec<Net>> = LazyLock::new(|| {
    nets(&[
        "0.0.0.0/8",
        "10.0.0.0/8",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "240.0.0.0/4",
        "::1/128",
        "::/128",
        "64:ff9b:1::/48",
        "100::/64",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20",
        "fc00::/7",
        "fe80::/10",
    ])
});
/// Within those, and not private
static PUBLIC: LazyLock<Vec<Net>> = LazyLock::new(|| {
    nets(&[
        "192.0.0.9/32",
        "192.0.0.10/32",
        "2001:1::1/128",
        "2001:1::2/128",
        "2001:3::/32",
        "2001:4:112::/48",
        "2001:20::/28",
        "2001:30::/28",
    ])
});
/// The carrier-grade range, which Tailscale's addresses are in
static CARRIER_GRADE: LazyLock<Vec<Net>> = LazyLock::new(|| nets(&["100.64.0.0/10"]));
/// The IPv6 networks of IPv4 addresses: mapped, and NAT64's
static MAPPED: LazyLock<Vec<Net>> = LazyLock::new(|| nets(&["::ffff:0:0/96"]));
static AS_IPV4: LazyLock<Vec<Net>> = LazyLock::new(|| nets(&["::ffff:0:0/96", "64:ff9b::/96"]));
static PRIVATE6: LazyLock<Vec<Net>> = LazyLock::new(|| nets(&["fc00::/7"]));

/// Whether an address is of the local network: private, its own machine's, link-local or carrier-grade
fn is_local(ip: &Net) -> bool {
    let ip = ip.as_ipv4(&MAPPED);
    let within = |those: &[Net]| those.iter().any(|net| net.holds(&ip));
    within(&PRIVATE) && !within(&PUBLIC) || within(&CARRIER_GRADE)
}

/// What a name on the local network ends in
const LOCAL_SUFFIXES: [&str; 6] = [
    ".local",
    ".lan",
    ".home",
    ".internal",
    ".localdomain",
    ".home.arpa",
];

/// Whether a host, a name or an address with no port, is on the local network, by how it is written
pub fn local_host(host: &str) -> bool {
    let host = lower(host.trim_matches(['[', ']']));
    let host = host.trim_end_matches('.');
    let plain = host.split_once('%').map_or(host, |(plain, _)| plain);
    if let Some(ip) = Net::address(plain) {
        return is_local(&ip);
    }
    !host.is_empty()
        && (!host.contains('.')
            || host == "localhost"
            || LOCAL_SUFFIXES.iter().any(|suffix| host.ends_with(suffix)))
}

// ---- trusted proxies

/// `str(i).strip()` of each entry of a list, or of a text's parts between commas
fn entries(value: &Value) -> Option<Vec<String>> {
    let parts: Vec<String> = match value {
        Value::Array(items) => items.iter().map(py_str).collect(),
        Value::Str(text) => text.split(',').map(str::to_owned).collect(),
        _ => return None,
    };
    Some(parts.iter().map(|part| strip(part).to_owned()).collect())
}

fn proxies(value: &Value) -> Result<Plain, Refused> {
    let Some(items) = entries(value).filter(|items| items.len() <= PROXIES_MOST) else {
        return Err(format!(
            "Trusted proxies are up to {PROXIES_MOST} addresses or networks, comma-separated, or *."
        )
        .into());
    };
    let mut kept: Vec<String> = Vec::new();
    let mut held: Vec<Net> = Vec::new();
    for item in items.iter().filter(|item| !item.is_empty()) {
        if item == "*" {
            kept.push(item.clone());
            continue;
        }
        let Some((net, its_start)) = Net::network(item) else {
            return Err(format!(
                "“{}” isn't an address (like 172.18.0.2) or a network (like 172.16.0.0/12).",
                first(item, 60)
            )
            .into());
        };
        if !its_start {
            let one = item.split('/').next().unwrap_or_default();
            return Err(format!(
                "“{item}” isn't a network's start: it's in the network {net}. Give {net} to trust all of that \
                 network, or {one} for that one address."
            )
            .into());
        }
        if net.len == 0 {
            kept.push("*".to_owned());
            continue;
        }
        let written = if item.contains('/') {
            net.to_string()
        } else {
            net.address_text()
        };
        if !kept.contains(&written) {
            kept.push(written);
            held.push(net);
        }
    }
    if kept.is_empty() {
        return Err(
            "Give at least one trusted proxy: 127.0.0.1 is the server's own machine.".into(),
        );
    }
    if kept.iter().any(|item| item == "*") {
        if kept.len() > 1 {
            return Err(
                "* (or 0.0.0.0/0, ::/0) already trusts every address: give it alone.".into(),
            );
        }
        return Ok(Plain::text("*"));
    }
    if let Some(every) = every_address(&held) {
        return Err(format!(
            "Together these networks trust every {} address: give * instead, which asks you to confirm that any \
             client may then claim any address.",
            every.kind()
        )
        .into());
    }
    Ok(Plain::text(kept.join(", ")))
}

/// Every IPv4 or every IPv6 address, where the networks together are that
fn every_address(held: &[Net]) -> Option<Net> {
    [false, true]
        .into_iter()
        .flat_map(|v6| collapsed(held.iter(), v6))
        .find(|net| net.len == 0)
}

/// Whether the trusted proxies, as they are kept, trust an address
pub fn proxies_cover(kept: &str, address: &str) -> bool {
    if kept == "*" {
        return true;
    }
    let Some(address) = Net::address(address) else {
        return false;
    };
    kept.split(", ")
        .filter_map(Net::network)
        .any(|(net, _)| net.holds(&address))
}

/// Whether a network is wider than a proxy's: than an IPv4 /8 or an IPv6 /29, but for a private IPv6 one
fn too_wide(net: &Net) -> bool {
    if net.v6 {
        net.len < 29 && !PRIVATE6.iter().any(|private| private.holds(net))
    } else {
        net.len < 8
    }
}

fn published(value: &Value, port: &Published) -> Result<Plain, Refused> {
    if is_blank(value) || matches!(value, Value::Array(items) if items.is_empty()) {
        return Ok(Plain::text(""));
    }
    let items = entries(value)
        .or_else(|| entries(&Value::Str(py_str(value))))
        .unwrap_or_default();
    let held: Vec<Net> = items
        .iter()
        .filter_map(|item| Net::network(item).map(|(net, _)| net))
        .collect();
    if items.iter().any(|item| item == "*") || every_address(&held).is_some() {
        return Err(port.every.into());
    }
    let whose = port.whose;
    let narrower = "a network no wider than /8 for IPv4 or /29 for IPv6 (a private IPv6 one, inside fc00::/7, at any \
                    width).";
    let counted: Vec<Net> = held.iter().map(|net| net.as_ipv4(&AS_IPV4)).collect();
    if let Some((wide, _)) = held.iter().zip(&counted).find(|(_, as4)| too_wide(as4)) {
        return Err(format!(
            "{whose} trusted proxies can't include {wide}: that's wider than a proxy's network. Give the reverse \
             proxy's own address, or {narrower}"
        )
        .into());
    }
    let together = [false, true]
        .into_iter()
        .flat_map(|v6| collapsed(counted.iter(), v6))
        .find(too_wide);
    if let Some(wide) = together {
        return Err(format!(
            "{whose} trusted proxies can't include networks that together make {wide}: that's wider than a proxy's \
             network. Give the reverse proxy's own address, or {narrower}"
        )
        .into());
    }
    proxies(value)
}

/// A network this short or shorter trusts real clients at large
const WIDEST: u32 = 3;

/// Whether trusted proxies, as text, trust every client or a share of the internet no proxy needs: `*`, a network of 3
/// bits or fewer, alone or of several together, or one that holds every mapped IPv4 address. An entry that is no
/// address is left aside
pub fn trusts_everyone(text: &str) -> bool {
    let mut held = Vec::new();
    for item in text.split(',').map(strip) {
        if item == "*" {
            return true;
        }
        if let Some((net, _)) = Net::network(item) {
            held.push(net.as_ipv4(&MAPPED));
        }
    }
    [false, true]
        .into_iter()
        .flat_map(|v6| collapsed(held.iter(), v6))
        .any(|net| net.len <= WIDEST)
}

/// Of a list of proxies that its check refuses: the entries that pass, one by one in their order, each with those kept
/// before it, and the entries left out
pub(crate) fn passing(check: &Check, value: &Value, data: &Path) -> (Vec<String>, Vec<String>) {
    let (mut kept, mut left): (Vec<String>, Vec<String>) = (Vec::new(), Vec::new());
    let items = entries(value).unwrap_or_default();
    for item in items.into_iter().filter(|item| !item.is_empty()) {
        // one more than there can be is refused whatever it is
        if kept.len() == PROXIES_MOST {
            left.push(item);
            continue;
        }
        kept.push(item);
        if check.check(&listed(&kept), data).is_err() {
            left.extend(kept.pop());
        }
    }
    (kept, left)
}

pub(crate) fn listed(items: &[String]) -> Value {
    Value::Array(items.iter().cloned().map(Value::Str).collect())
}

/// What is taken of trusted proxies that the environment sets and the check refuses: the entries that pass, and with
/// none this machine's own. `*` among others is left out
pub(crate) fn proxies_kept(text: &str) -> Plain {
    let parts: Vec<&str> = text
        .split(',')
        .map(strip)
        .filter(|part| !part.is_empty())
        .collect();
    let mut kept: Vec<String> = Vec::new();
    for part in &parts {
        if *part == "*" && parts.len() > 1 || kept.len() == PROXIES_MOST {
            continue;
        }
        kept.push((*part).to_owned());
        if proxies(&listed(&kept)).is_err() {
            kept.pop();
        }
    }
    proxies(&listed(&kept)).unwrap_or(Plain::Text("127.0.0.1".into()))
}

// ---- the sharing address

const SHARING_SAYS: &str = "The sharing address is an address like https://share.example.org: https://, then a name (and \
                            a port, if it isn't 443), with nothing after it.";

/// What `urllib.parse.urlsplit` makes of an origin's text: the scheme, what stands between `//` and the path, and the
/// path. None where it raises
pub(crate) fn split_url(text: &str) -> Option<(String, String, String)> {
    let url: String = text
        .trim_start_matches(|c| c <= ' ')
        .chars()
        .filter(|c| !matches!(c, '\t' | '\r' | '\n'))
        .collect();
    let is_scheme = |scheme: &str| {
        scheme.starts_with(|c: char| c.is_ascii_alphabetic())
            && scheme
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.'))
    };
    let (scheme, rest) = match url.split_once(':') {
        Some((scheme, rest)) if is_scheme(scheme) => (scheme.to_ascii_lowercase(), rest),
        _ => (String::new(), url.as_str()),
    };
    let (place, after) = match rest.strip_prefix("//") {
        Some(rest) => match rest
            .find(['/', '?', '#'])
            .and_then(|at| rest.split_at_checked(at))
        {
            Some((place, after)) => (place, after),
            None => (rest, ""),
        },
        None => ("", rest),
    };
    let (_, host) = place.rsplit_once('@').unwrap_or(("", place));
    if place.contains('[') != place.contains(']') {
        return None;
    }
    if place.contains('[') {
        let (before, inside) = host.split_once('[').unwrap_or_default();
        let (inside, port) = inside.split_once(']').unwrap_or((inside, ""));
        if !before.is_empty() || !(port.is_empty() || port.starts_with(':')) {
            return None;
        }
        let of_the_future = inside
            .strip_prefix(['v', 'V'])
            .and_then(|rest| rest.split_once('.'))
            .is_some_and(|(version, rest)| {
                let hex = version.bytes().all(|b| b.is_ascii_hexdigit());
                hex && !version.is_empty() && !rest.is_empty()
            });
        if !of_the_future && !Net::address(inside).is_some_and(|ip| ip.v6) {
            return None;
        }
    }
    // a character that is several once normalised, one of these among them
    if !place.is_ascii() {
        let text: String = place
            .chars()
            .filter(|c| !matches!(c, '@' | ':' | '#' | '?'))
            .collect();
        let plain = nfkc(&text);
        if plain != text && plain.contains(['/', '?', '#', '@', ':']) {
            return None;
        }
    }
    let path = after.split(['#', '?']).next().unwrap_or_default();
    Some((scheme, place.to_owned(), path.to_owned()))
}

/// The host and the port of what stands between `//` and the path; None for a port that isn't one
fn host_and_port(place: &str) -> Option<(String, Option<u16>)> {
    let (_, host) = place.rsplit_once('@').unwrap_or(("", place));
    let (host, port) = match host.split_once('[') {
        Some((_, inside)) => {
            let (host, after) = inside.split_once(']').unwrap_or((inside, ""));
            (host, after.split_once(':').unwrap_or_default().1)
        }
        None => host.split_once(':').unwrap_or((host, "")),
    };
    let port = if port.is_empty() {
        None
    } else if port.bytes().all(|b| b.is_ascii_digit()) {
        Some(port.parse().ok()?)
    } else {
        return None;
    };
    Some((lower(host), port))
}

/// Letters, digits, `-` and `_` between dots, the last part no number as a browser reads one: to it a name that ends in
/// one is an IPv4 address in a way of its own
fn is_host_name(host: &str) -> bool {
    let label = |label: &str| {
        (1..=63).contains(&label.len())
            && !label.starts_with('-')
            && !label.ends_with('-')
            && label
                .bytes()
                .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_' | b'-'))
    };
    let last = host.rsplit('.').next().unwrap_or_default();
    let is_number = last.bytes().all(|b| b.is_ascii_digit())
        || last
            .strip_prefix("0x")
            .is_some_and(|hex| hex.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')));
    host.len() <= 253 && host.split('.').all(label) && !is_number
}

fn sharing_address(value: &Value) -> Result<Plain, Refused> {
    if is_blank(value) {
        return Ok(Plain::text(""));
    }
    let typed = strip(short(value, 300).ok_or(SHARING_SAYS)?);
    let (scheme, place, path) = split_url(typed).ok_or(SHARING_SAYS)?;
    let (host, port) = host_and_port(&place).ok_or(SHARING_SAYS)?;
    if place.contains('@') {
        return Err("Give the sharing address without a username or password in it.".into());
    }
    let own_port = match scheme.as_str() {
        "https" => 443,
        "http" => 80,
        _ => return Err(SHARING_SAYS.into()),
    };
    // never a zone: an origin has none
    let ip = Net::address(&host).filter(|ip| ip.scope.is_none());
    let in_brackets = ip.as_ref().is_some_and(|ip| ip.v6);
    if !(ip.is_some() || is_host_name(&host))
        || place.starts_with('[') != in_brackets
        || port == Some(0)
        || !matches!(path.as_str(), "" | "/")
        || typed.contains(['?', '#'])
        || typed.contains(is_space)
    {
        return Err(SHARING_SAYS.into());
    }
    if scheme == "http" && !local_host(&host) {
        return Err(format!(
            "“{}” would open shared links unencrypted over the internet: use https://. http:// is only for an address \
             on your own network (like 192.168.1.20, or a name like share.lan).",
            first(typed, 60)
        )
        .into());
    }
    let host = match ip {
        Some(ip) if ip.v6 => format!("[{}]", ip.address_text()),
        _ => host,
    };
    let port = port
        .filter(|port| *port != own_port)
        .map_or_else(String::new, |port| format!(":{port}"));
    Ok(Plain::text(format!("{scheme}://{host}{port}")))
}

/// The host of an address as it is kept
pub(crate) fn host_of(address: &str) -> String {
    split_url(address)
        .and_then(|(_, place, _)| host_and_port(&place))
        .map_or_else(String::new, |(host, _)| host)
}

/// Whether a certificate's names cover a host: the same name or address, or a wildcard's one label
pub fn names_cover(names: &[String], host: &str) -> bool {
    let plain = |host: &str| {
        let host = lower(strip(host).trim_matches(['[', ']']));
        let host = host.trim_end_matches('.');
        Net::address(host).map_or_else(|| host.to_owned(), |ip| ip.address_text())
    };
    let host = plain(host);
    let above = host.split_once('.').map(|(_, above)| above);
    names.iter().map(|name| plain(name)).any(|name| {
        name == host
            || name
                .strip_prefix("*.")
                .is_some_and(|name| above == Some(name))
    })
}

// ---- the others

fn time_zone(value: &Value) -> Result<Plain, Refused> {
    let plain = |b: u8| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'+' | b'-');
    let name = short(value, 64).map(strip).filter(|name| {
        name.starts_with(|c: char| c.is_ascii_alphabetic())
            && name.split('/').count() <= 3
            && name
                .split('/')
                .all(|part| !part.is_empty() && part.bytes().all(plain))
    });
    let Some(name) = name else {
        return Err("A time zone is a name like America/Chicago or Europe/Paris.".into());
    };
    // without a time zone database there is nothing to hold a name to
    let known = name != "posixrules" && Zone::named(name).is_some();
    if !known && !jiff::tz::db().is_definitively_empty() {
        return Err(format!("There's no time zone called {name}.").into());
    }
    Ok(Plain::text(name))
}

fn url_base(value: &Value) -> Result<Plain, Refused> {
    let Some(typed) = short(value, 100) else {
        return Err("A URL base is a path such as /sanguity, at most 100 characters.".into());
    };
    let typed = strip(typed);
    if matches!(typed, "" | "/") {
        return Ok(Plain::text(""));
    }
    let base = typed.trim_matches('/');
    let plain = |b: u8| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'~' | b'-');
    let part = |part: &str| !matches!(part, "" | "." | "..") && part.bytes().all(plain);
    if !base.split('/').all(part) {
        return Err(
            "A URL base is a path such as /sanguity: letters, digits and . _ ~ - between the slashes.".into(),
        );
    }
    let start = base.split('/').next().unwrap_or_default();
    if ["api", "js", "css", "fonts", "icons", "connect"]
        .contains(&start.to_ascii_lowercase().as_str())
    {
        return Err(
            format!("A URL base can't start with /{start}: Sanguity's own addresses do.").into(),
        );
    }
    Ok(Plain::text(format!("/{base}")))
}

fn data_file(value: &Value, what: &str, data: &Path) -> Result<Plain, Refused> {
    let Some(typed) = short(value, 300) else {
        return Err(
            format!("{what} is a file's path in the data folder, at most 300 characters.").into(),
        );
    };
    let typed = strip(typed);
    if typed.is_empty() {
        return Ok(Plain::text(""));
    }
    let within = || {
        let root = real_path(data)?;
        // no file's name holds a null
        let full = real_path(&root.join(typed)).filter(|_| !typed.contains('\0'))?;
        let rest = full.strip_prefix(&root).ok()?.to_str()?;
        (!rest.is_empty()).then(|| rest.to_owned())
    };
    within().map(Plain::text).ok_or_else(|| {
        format!(
            "{what} must be a file in the data folder ({}), such as tls/cert.pem.",
            data.display()
        )
        .into()
    })
}

/// `os.path.realpath`: the path with every link followed, and a part that isn't there left as it is. None past 100
/// links, which one that leads back to itself comes to
fn real_path(path: &Path) -> Option<PathBuf> {
    let mut left: Vec<PathBuf> = parts(&std::path::absolute(path).ok()?);
    let mut at = PathBuf::from("/");
    let mut links = 0;
    while let Some(part) = left.pop() {
        if part.as_os_str() == ".." {
            at.pop();
            continue;
        }
        let next = at.join(&part);
        let Ok(to) = std::fs::read_link(&next) else {
            at = next;
            continue;
        };
        links += 1;
        if links > LINKS_MOST {
            return None;
        }
        if to.is_absolute() {
            at = PathBuf::from("/");
        }
        left.extend(parts(&to));
    }
    Some(at)
}

/// A path's parts, the last one first
fn parts(path: &Path) -> Vec<PathBuf> {
    path.components()
        .rev()
        .filter(|part| matches!(part, Component::Normal(_) | Component::ParentDir))
        .map(|part| PathBuf::from(part.as_os_str()))
        .collect()
}

fn one_of(value: &Value, choices: Choices, what: &str) -> Result<Plain, Refused> {
    let typed = match value {
        Value::Str(text) => lower(strip(text)),
        _ => String::new(),
    };
    match choices.iter().find(|(word, _)| *word == typed) {
        Some((word, _)) => Ok(Plain::Text((*word).into())),
        None => {
            let labels: Vec<&str> = choices.iter().map(|(_, label)| *label).collect();
            Err(format!("{what} is one of: {}.", labels.join(", ")).into())
        }
    }
}

fn proxy_address(value: &Value) -> Result<Plain, Refused> {
    let Some(typed) = short(value, 300) else {
        return Err(
            "The proxy is an address such as http://proxy.lan:3128 or socks5://10.0.0.2:1080."
                .into(),
        );
    };
    let typed = lower(strip(typed));
    let typed = typed.trim_end_matches('/');
    if typed.is_empty() {
        return Ok(Plain::text(""));
    }
    if typed.contains('@') {
        return Err(
            "Give the proxy's username and password in their own fields, not in its address."
                .into(),
        );
    }
    let is_address = typed
        .strip_prefix("http://")
        .or_else(|| typed.strip_prefix("socks5://"))
        .and_then(|rest| rest.rsplit_once(':'))
        .is_some_and(|(host, port)| {
            is_proxy_host(host)
                && is(&PORT, port)
                && parse_float(port).is_some_and(|port| (1.0..=65535.0).contains(&port))
        });
    if !is_address {
        return Err(
            "The proxy is an address such as http://proxy.lan:3128 or socks5://10.0.0.2:1080: http or socks5, its \
             host, and its port."
                .into(),
        );
    }
    Ok(Plain::text(typed))
}

fn is_proxy_host(host: &str) -> bool {
    if let Some(inside) = host.strip_prefix('[') {
        return inside.strip_suffix(']').is_some_and(|ip| {
            !ip.is_empty()
                && ip
                    .bytes()
                    .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f' | b':' | b'.'))
        });
    }
    let plain = |c: char| matches!(c, 'a'..='z' | '0'..='9');
    (1..=253).contains(&host.len())
        && host.starts_with(plain)
        && host.ends_with(plain)
        && host.chars().all(|c| plain(c) || matches!(c, '.' | '-'))
}

fn proxy_user(value: &Value) -> Result<Plain, Refused> {
    short(value, 100)
        .filter(|typed| !typed.contains(':'))
        .map(strip)
        .filter(|typed| typed.bytes().all(|b| (0x21..=0x7e).contains(&b)))
        .map(Plain::text)
        .ok_or_else(|| {
            "The proxy's username is up to 100 letters, digits and signs, with no spaces or colon."
                .into()
        })
}

fn bypass(value: &Value) -> Result<Plain, Refused> {
    let Some(items) = entries(value).filter(|items| items.len() <= BYPASS_MOST) else {
        return Err(format!(
            "The proxy's bypass list is up to {BYPASS_MOST} names, addresses or networks, comma-separated."
        )
        .into());
    };
    let mut kept: Vec<String> = Vec::new();
    for item in items {
        let item = lower(&item);
        let item = if item.starts_with("*.") {
            item.strip_prefix('*').unwrap_or_default()
        } else {
            &item
        };
        if item.is_empty() {
            continue;
        }
        let address = if item.contains('/') {
            Net::network(item).map(|(net, _)| net.to_string())
        } else {
            Net::address(item.trim_matches(['[', ']'])).map(|ip| ip.address_text())
        };
        let named = item.trim_end_matches('.');
        let Some(written) = address.or_else(|| is_bypass_name(named).then(|| named.to_owned()))
        else {
            return Err(format!(
                "“{}” isn't a name (proxy.lan, .example.org), an address or a network (10.0.0.0/8).",
                first(named, 60)
            )
            .into());
        };
        if !kept.contains(&written) {
            kept.push(written);
        }
    }
    Ok(Plain::text(kept.join(", ")))
}

fn is_bypass_name(name: &str) -> bool {
    let plain = |b: u8| matches!(b, b'a'..=b'z' | b'0'..=b'9');
    name.strip_prefix('.')
        .unwrap_or(name)
        .split('.')
        .all(|label| {
            (1..=63).contains(&label.len())
                && label.bytes().next().is_some_and(plain)
                && label.bytes().all(|b| plain(b) || b == b'-')
        })
}
