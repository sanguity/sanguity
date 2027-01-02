//! The cookies, as they are named, read and set

use std::fmt;

use http::header::{COOKIE, HeaderMap, HeaderValue};
use jiff::Timestamp;
use jiff::tz::TimeZone;
use pycompat::text::strip;
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

const SESSION: &str = "sg_session";
/// The cookie of a browser that has signed in to an account before
const DEVICE: &str = "sg_device";
/// Days it is kept
pub const DEVICE_DAYS: i64 = 365;
/// The longest token read
const LONGEST_TOKEN: usize = 200;

/// A token out of a cookie, which shows nothing and is cleared after use
pub struct Token(Zeroizing<String>);

impl Token {
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Token {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Token")
    }
}

/// A cookie's name and path
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Place {
    pub name: String,
    pub path: String,
}

/// The names under this URL base
#[derive(Debug, Clone)]
pub struct Names {
    /// The session's over HTTPS: a `__Host-` cookie at `/`
    secure: Place,
    /// The session's over plain HTTP
    plain: Place,
    device: Place,
}

impl Names {
    /// The session cookie over HTTPS (`secure`) or plain HTTP
    pub fn session(&self, secure: bool) -> &Place {
        if secure { &self.secure } else { &self.plain }
    }

    /// The known browser's, which is sent to the sign-in endpoint alone
    pub fn device(&self) -> &Place {
        &self.device
    }
}

/// The names under this URL base, `""` for the address's root. Under a base each name ends in a print of it, so that
/// two installs on one host never share a cookie.
pub fn names(base: &str) -> Names {
    let suffix = if base.is_empty() {
        String::new()
    } else {
        let print = Sha256::digest(base.as_bytes());
        print
            .iter()
            .take(3)
            .fold(String::from("-"), |so_far, byte| {
                format!("{so_far}{byte:02x}")
            })
    };
    Names {
        secure: Place {
            name: format!("__Host-{SESSION}{suffix}"),
            path: "/".into(),
        },
        plain: Place {
            name: format!("{SESSION}{suffix}"),
            path: format!("{base}/"),
        },
        device: Place {
            name: DEVICE.into(),
            path: format!("{base}/api/login"),
        },
    }
}

/// A quoted value as Python's cookies read one: the quotes off, and `\` before three octal digits or any character
fn unquoted(value: &str) -> Zeroizing<String> {
    let inner = value
        .strip_prefix('"')
        .and_then(|rest| rest.strip_suffix('"'));
    let Some(inner) = inner else {
        return Zeroizing::new(value.to_owned());
    };
    let mut out = Zeroizing::new(String::with_capacity(value.len()));
    let mut rest = inner.chars();
    while let Some(c) = rest.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        let mut ahead = rest.clone();
        let mut digit = |most| {
            ahead
                .next()
                .and_then(|d| d.to_digit(8))
                .filter(|&d| d <= most)
        };
        let octal = match (digit(3), digit(7), digit(7)) {
            (Some(a), Some(b), Some(c)) => char::from_u32(a * 64 + b * 8 + c),
            _ => None,
        };
        match octal {
            Some(octal) => {
                out.push(octal);
                rest = ahead;
            }
            // a `\` that ends the value stays
            None => out.push(rest.next().unwrap_or('\\')),
        }
    }
    out
}

/// The cookie of this name, as the Python server reads `Cookie` headers: every header, the last of a name winning,
/// bytes as Latin-1. A name is trimmed of space and tab alone, a value of every blank.
pub fn get(headers: &HeaderMap, name: &str) -> Option<Token> {
    let mut found = None;
    for header in headers.get_all(COOKIE) {
        // two bytes at most for each of Latin-1's, so that no shorter copy is left behind
        let mut text = Zeroizing::new(String::with_capacity(header.len() * 2));
        text.extend(header.as_bytes().iter().map(|&byte| char::from(byte)));
        for chunk in text.split(';') {
            let (key, value) = chunk.split_once('=').unwrap_or(("", chunk));
            if key.trim_matches([' ', '\t']) == name {
                found = Some(unquoted(strip(value)));
            }
        }
    }
    found.map(Token)
}

/// [`get`], where what is there can be a token: not empty, and no longer than one is read
pub fn token(headers: &HeaderMap, name: &str) -> Option<Token> {
    get(headers, name)
        .filter(|token| !token.0.is_empty() && token.0.chars().count() <= LONGEST_TOKEN)
}

fn header(text: &str) -> Option<HeaderValue> {
    // weakened: a value with a control character is no header; the caller is told with None
    let mut value = HeaderValue::from_str(text).ok()?;
    value.set_sensitive(true);
    Some(value)
}

/// `Set-Cookie` of a cookie kept `max_age` seconds. None for a value that isn't a token's characters.
pub fn set(place: &Place, value: &str, max_age: i64, secure: bool) -> Option<HeaderValue> {
    let Place { name, path } = place;
    let legal = |c: char| c.is_ascii_alphanumeric() || "!#$%&'*+-.^_`|~:".contains(c);
    if value.is_empty() || !value.chars().all(legal) {
        return None;
    }
    let secure = if secure { "; Secure" } else { "" };
    let text = Zeroizing::new(format!(
        "{name}={value}; HttpOnly; Max-Age={max_age}; Path={path}; SameSite=strict{secure}"
    ));
    header(&text)
}

/// `Set-Cookie` that takes a cookie away; `now` in seconds since 1970
pub fn clear(place: &Place, secure: bool, now: i64) -> Option<HeaderValue> {
    let Place { name, path } = place;
    // weakened: a time no date can hold gives no header
    let at = TimeZone::UTC.to_datetime(Timestamp::from_second(now).ok()?);
    let at = at.strftime("%a, %d %b %Y %H:%M:%S GMT");
    let secure = if secure { "; Secure" } else { "" };
    header(&format!(
        "{name}=\"\"; expires={at}; HttpOnly; Max-Age=0; Path={path}; SameSite=strict{secure}"
    ))
}
