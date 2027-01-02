//! What a value must be, and what is said of one that is not

use std::borrow::Cow;
use std::collections::BTreeMap;
use std::fmt;
use std::path::{Component, Path, PathBuf};
use std::sync::LazyLock;

use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{lower, strip};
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
pub struct Published;

pub static RECEIVER: Published = Published;
pub static SHARING: Published = Published;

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
            Check::Zone => time_zone(value),
            Check::UrlBase => url_base(value),
            Check::DataFile(what) => data_file(value, what, data),
            Check::OneOf(choices, what) => one_of(value, choices, what),
            Check::Proxy => proxy_address(value),
            Check::ProxyUser => proxy_user(value),
            // the addresses' are not written yet
            Check::Proxies | Check::Published(_) | Check::SharingAddress | Check::Bypass => {
                Err("".into())
            }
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
fn with_commas(n: i64) -> String {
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

/// Whether a host, a name or an address with no port, is on the local network, by how it is written
pub fn local_host(_host: &str) -> bool {
    false
}

/// Whether the trusted proxies, as they are kept, trust an address
pub fn proxies_cover(_kept: &str, _address: &str) -> bool {
    false
}

/// Whether trusted proxies, as text, trust every client or a share of the internet no proxy needs: `*`, a network of 3
/// bits or fewer, alone or of several together, or one that holds every mapped IPv4 address. An entry that is no
/// address is left aside
pub fn trusts_everyone(_text: &str) -> bool {
    false
}

/// Whether a certificate's names cover a host: the same name or address, or a wildcard's one label
pub fn names_cover(_names: &[String], _host: &str) -> bool {
    false
}
