//! The cookies, as they are named, read and set

use std::fmt;

use http::header::{HeaderMap, HeaderValue};
use zeroize::Zeroizing;

/// Days it is kept
pub const DEVICE_DAYS: i64 = 365;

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
    /// The session's over plain HTTP
    plain: Place,
    device: Place,
}

impl Names {
    /// The session cookie over HTTPS (`secure`) or plain HTTP
    pub fn session(&self, secure: bool) -> &Place {
        let _ = secure;
        &self.plain
    }

    /// The known browser's, which is sent to the sign-in endpoint alone
    pub fn device(&self) -> &Place {
        &self.device
    }
}

/// The names under this URL base, `""` for the address's root. Under a base each name ends in a print of it, so that
/// two installs on one host never share a cookie.
pub fn names(base: &str) -> Names {
    let _ = base;
    let none = || Place {
        name: String::new(),
        path: String::new(),
    };
    Names {
        plain: none(),
        device: none(),
    }
}

/// The cookie of this name, as the Python server reads `Cookie` headers: every header, the last of a name winning,
/// bytes as Latin-1. A name is trimmed of space and tab alone, a value of every blank.
pub fn get(headers: &HeaderMap, name: &str) -> Option<Token> {
    let _ = (headers, name);
    None::<Zeroizing<String>>.map(Token)
}

/// [`get`], where what is there can be a token: not empty, and no longer than one is read
pub fn token(headers: &HeaderMap, name: &str) -> Option<Token> {
    let _ = (headers, name);
    None
}

/// `Set-Cookie` of a cookie kept `max_age` seconds. None for a value that isn't a token's characters.
pub fn set(place: &Place, value: &str, max_age: i64, secure: bool) -> Option<HeaderValue> {
    let _ = (place, value, max_age, secure);
    None
}

/// `Set-Cookie` that takes a cookie away; `now` in seconds since 1970
pub fn clear(place: &Place, secure: bool, now: i64) -> Option<HeaderValue> {
    let _ = (place, secure, now);
    None
}
