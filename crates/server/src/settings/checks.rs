//! What a value must be, and what is said of one that is not

use std::borrow::Cow;
use std::collections::BTreeMap;
use std::fmt;
use std::path::Path;

use pycompat::json::{Int, Value};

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
    pub fn check(&self, _value: &Value, _data: &Path) -> Result<Plain, Refused> {
        Err("".into())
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
