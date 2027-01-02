//! A provider's ID token, checked as `server/oidc.py`'s `verify` checks it: its signature against the provider's
//! keys (RS256 or ES256 alone), then what it says: who issued it, for whom, when, for which sign-in and about
//! whom. It takes base64url as it is written out and no other way, JSON as UTF-8 without a repeated name or half a
//! character, and a time that is a number from 0 to [`MOST_TIME`].

use std::fmt;

use pycompat::json::Value;

/// Seconds of difference between two clocks that is allowed for `exp`, `iat` and `nbf`
pub const SKEW: f64 = 120.0;
/// Seconds ago a token may have been issued, beyond [`SKEW`]: it was just asked for
pub const IAT_MOST: f64 = 600.0;
/// The latest time a token may name, in seconds since 1970
pub const MOST_TIME: f64 = 1e12;
/// The longest token read
pub const MOST_TOKEN: usize = 16_384;
/// The most keys of a provider's set that are looked at
pub const MOST_KEYS: usize = 50;

/// A key's public half
#[derive(Clone)]
enum Public {
    Rsa {
        n: Vec<u8>,
        e: Vec<u8>,
    },
    /// The point, uncompressed
    Ec(Vec<u8>),
}

/// A key of a provider's set
#[derive(Clone)]
pub struct Jwk;

impl fmt::Debug for Jwk {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Jwk")
    }
}

impl Jwk {
    /// Whether it is a signing key of a signature that is taken
    pub fn usable(&self) -> bool {
        false
    }
}

fn rsa(n: Option<Vec<u8>>, e: Option<Vec<u8>>) -> Option<Public> {
    let _ = (n, e);
    None
}

/// A point of P-256. Whether it lies on the curve is looked at where a signature is checked.
fn point(x: Option<Vec<u8>>, y: Option<Vec<u8>>) -> Option<Public> {
    let _ = (x, y);
    None
}

/// The keys of a provider's set (`{"keys": [...]}`): its objects, at most [`MOST_KEYS`] of them
pub fn keys_in(set: &Value) -> Vec<Jwk> {
    let _ = set;
    Vec::new()
}

/// What a token must say
pub struct Want<'a> {
    /// The issuer, as its discovery document names itself
    pub issuer: &'a str,
    pub client_id: &'a str,
    /// The nonce this sign-in was started with
    pub nonce: &'a str,
}

impl fmt::Debug for Want<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Want")
    }
}

/// What a token that passed says
pub struct Claims;

impl fmt::Debug for Claims {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Claims")
    }
}

impl Claims {
    /// `sub`: whom the provider means
    pub fn subject(&self) -> &str {
        ""
    }

    /// `auth_time`: when the provider says it signed its person in, in whole seconds; None where it didn't say
    pub fn signed_in_at(&self) -> Option<i64> {
        None
    }

    /// The name the provider gives the person, to show
    pub fn shown_name(&self) -> Option<String> {
        None
    }
}

/// Why a token is not taken, in words for the person and the log
pub struct Refused;

impl Refused {
    /// The status such a sign-in is answered with
    pub fn status(&self) -> u16 {
        401
    }
}

impl fmt::Display for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("")
    }
}

impl fmt::Debug for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Refused")
    }
}

/// Why [`verify`] gave no claims
pub enum TokenError<E> {
    Refused(Refused),
    /// The provider's keys couldn't be had
    Keys(E),
}

impl<E> fmt::Debug for TokenError<E> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            TokenError::Refused(_) => "TokenError::Refused",
            TokenError::Keys(_) => "TokenError::Keys",
        })
    }
}

/// The claims of `token`, once its signature is a key's of the provider and what it says is right. `keys` gives the
/// provider's keys, and is asked once more, with `true`, where they hold none the token could be checked with.
/// `now` is seconds since 1970.
pub fn verify<E>(
    token: &str,
    keys: &mut dyn FnMut(bool) -> Result<Vec<Jwk>, E>,
    want: &Want<'_>,
    now: f64,
) -> Result<Claims, TokenError<E>> {
    let _ = (token, keys, want, now);
    Err(TokenError::Refused(Refused))
}

/// Whether the provider says the person used more than one factor: `amr` says `mfa` or names methods of two factors
/// (something known, something had, something one is), or `acr` is the one the admin set
pub fn multi_factor(claims: &Claims, acr: &str) -> bool {
    let _ = (claims, acr);
    false
}

/// `bytes` in base64url without padding, or in base64 as it is padded (`standard`), added to `out`
pub(crate) fn b64_write(bytes: &[u8], standard: bool, out: &mut String) {
    let _ = (bytes, standard, out);
}

/// The bytes of a base64url text written the one way it is written: no padding, and no bit set that names nothing
fn b64_read(text: &str) -> Option<Vec<u8>> {
    let _ = text;
    None
}

#[cfg(test)]
#[path = "../../tests/unit/token.rs"]
mod tests;
