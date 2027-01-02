//! What a value must be, and what is said of one that is not

use std::borrow::Cow;
use std::collections::BTreeMap;
use std::fmt;
use std::path::Path;

use pycompat::json::Value;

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
        Value::Null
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
    pub fn check(&self, _value: &Value, _data: &Path) -> Result<Plain, Refused> {
        Err("".into())
    }

    /// The least and the most of a number
    pub fn bounds(&self) -> Option<(i64, i64)> {
        None
    }

    pub fn choices(&self) -> Option<Choices> {
        None
    }
}

// ---- numbers

// ---- addresses and networks, as Python's `ipaddress` reads and writes them

/// Whether a host, a name or an address with no port, is on the local network, by how it is written
pub fn local_host(_host: &str) -> bool {
    false
}

// ---- trusted proxies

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

// ---- the sharing address

/// Whether a certificate's names cover a host: the same name or address, or a wildcard's one label
pub fn names_cover(_names: &[String], _host: &str) -> bool {
    false
}

// ---- the others
