//! A provider's ID token, checked as `server/oidc.py`'s `verify` checks it: its signature against the provider's
//! keys (RS256 or ES256 alone), then what it says: who issued it, for whom, when, for which sign-in and about
//! whom. It takes base64url as it is written out and no other way, JSON as UTF-8 without a repeated name or half a
//! character, and a time that is a number from 0 to [`MOST_TIME`].

use std::fmt;

use aws_lc_rs::signature::{self, RsaPublicKeyComponents, UnparsedPublicKey};
use pycompat::json::{self, Int, Object, Options, Value};
use pycompat::text::{first, join_words, strip};
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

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
/// The most keys of one id a signature is tried with
const MOST_TRIED: usize = 10;
/// How many arrays and objects may lie inside each other
const DEEPEST: usize = 100;
/// The sizes of an RSA key taken, in bits
const RSA_BITS: std::ops::RangeInclusive<usize> = 2048..=8192;
/// The largest RSA public exponent taken, in bits
const RSA_EXPONENT_BITS: u32 = 33;
/// The authentication methods of RFC 8176 by the factor each is: something known, had, or that one is. The rest
/// say nothing of factors.
const FACTORS: [&[&str]; 3] = [
    &["pwd", "pin", "kba"],
    &["hwk", "swk", "otp", "sms", "tel", "sc"],
    &["fpt", "face", "iris", "retina", "vbm"],
];

/// The signature a token says it has
#[derive(Clone, Copy, PartialEq, Eq)]
enum Alg {
    Rs256,
    Es256,
}

impl Alg {
    fn named(name: &str) -> Option<Alg> {
        match name {
            "RS256" => Some(Alg::Rs256),
            "ES256" => Some(Alg::Es256),
            _ => None,
        }
    }
}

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
pub struct Jwk {
    kid: Option<String>,
    /// The signature it is for, by its kind, use, operations, `alg` and curve; None for any other key
    signs: Option<Alg>,
    /// None where what is written can't be a key of that signature
    public: Option<Public>,
}

impl fmt::Debug for Jwk {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Jwk")
    }
}

impl Jwk {
    /// The key one member of a set describes
    fn read(key: &Object) -> Jwk {
        // what is absent says nothing; what is there and is something else says no
        let is = |name: &str, wanted: &str| match key.get(name) {
            None => true,
            Some(Value::Str(said)) => said == wanted,
            Some(_) => false,
        };
        let verifies = match key.get("key_ops") {
            None => true,
            Some(Value::Array(ops)) => ops
                .iter()
                .any(|op| matches!(op, Value::Str(op) if op == "verify")),
            Some(_) => false,
        };
        let text = |name: &str| match key.get(name) {
            Some(Value::Str(said)) => Some(said.as_str()),
            _ => None,
        };
        let kind = match text("kty") {
            Some("RSA") if is("alg", "RS256") => Some(Alg::Rs256),
            Some("EC") if is("alg", "ES256") && text("crv") == Some("P-256") => Some(Alg::Es256),
            _ => None,
        };
        let signs = kind.filter(|_| is("use", "sig") && verifies);
        let number = |name: &str| text(name).and_then(b64_read);
        let public = match signs {
            Some(Alg::Rs256) => rsa(number("n"), number("e")),
            Some(Alg::Es256) => point(number("x"), number("y")),
            None => None,
        };
        Jwk {
            kid: text("kid").map(str::to_owned),
            signs,
            public,
        }
    }

    /// Whether it is a signing key of a signature that is taken
    pub fn usable(&self) -> bool {
        self.signs.is_some()
    }

    fn verifies(&self, signed: &[u8], sig: &[u8]) -> bool {
        match &self.public {
            Some(Public::Rsa { n, e }) => RsaPublicKeyComponents { n, e }
                .verify(&signature::RSA_PKCS1_2048_8192_SHA256, signed, sig)
                .is_ok(),
            Some(Public::Ec(point)) => {
                UnparsedPublicKey::new(&signature::ECDSA_P256_SHA256_FIXED, point)
                    .verify(signed, sig)
                    .is_ok()
            }
            None => false,
        }
    }
}

/// A number's bytes without the zeros in front of them
fn trimmed(bytes: &[u8]) -> &[u8] {
    let zeros = bytes.iter().take_while(|&&b| b == 0).count();
    bytes.get(zeros..).unwrap_or_default()
}

fn bits(number: &[u8]) -> usize {
    number.first().map_or(0, |top| {
        number.len() * 8 - usize::try_from(top.leading_zeros()).unwrap_or(0)
    })
}

fn rsa(n: Option<Vec<u8>>, e: Option<Vec<u8>>) -> Option<Public> {
    let (n, e) = (n?, e?);
    let (n, e) = (trimmed(&n), trimmed(&e));
    let exponent = (bits(e) <= usize::try_from(RSA_EXPONENT_BITS).unwrap_or(0))
        .then(|| e.iter().fold(0_u64, |sum, &b| (sum << 8) | u64::from(b)))?;
    let odd = n.last().is_some_and(|b| b & 1 == 1);
    (RSA_BITS.contains(&bits(n)) && odd && exponent >= 3 && exponent & 1 == 1).then(|| {
        Public::Rsa {
            n: n.to_vec(),
            e: e.to_vec(),
        }
    })
}

/// A point of P-256. Whether it lies on the curve is looked at where a signature is checked.
fn point(x: Option<Vec<u8>>, y: Option<Vec<u8>>) -> Option<Public> {
    let mut point = vec![4_u8];
    for half in [x?, y?] {
        let half = trimmed(&half);
        point.resize(point.len() + 32_usize.checked_sub(half.len())?, 0);
        point.extend_from_slice(half);
    }
    Some(Public::Ec(point))
}

/// The keys of a provider's set (`{"keys": [...]}`): its objects, at most [`MOST_KEYS`] of them
pub fn keys_in(set: &Value) -> Vec<Jwk> {
    let Value::Object(set) = set else {
        return Vec::new();
    };
    let Some(Value::Array(keys)) = set.get("keys") else {
        return Vec::new();
    };
    keys.iter()
        .filter_map(|key| match key {
            Value::Object(key) => Some(Jwk::read(key)),
            _ => None,
        })
        .take(MOST_KEYS)
        .collect()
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
pub struct Claims {
    said: Object,
    subject: String,
}

impl fmt::Debug for Claims {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Claims")
    }
}

impl Claims {
    /// `sub`: whom the provider means
    pub fn subject(&self) -> &str {
        &self.subject
    }

    /// `auth_time`: when the provider says it signed its person in, in whole seconds; None where it didn't say
    pub fn signed_in_at(&self) -> Option<i64> {
        // within 0 and MOST_TIME, so the whole part fits
        time(self.said.get("auth_time")).map(|at| at as i64)
    }

    /// The name the provider gives the person, to show
    pub fn shown_name(&self) -> Option<String> {
        ["preferred_username", "email", "name"]
            .into_iter()
            .find_map(|claim| match self.said.get(claim) {
                Some(Value::Str(name)) if !strip(name).is_empty() => {
                    Some(first(&join_words(name), 120).to_owned())
                }
                _ => None,
            })
    }
}

/// Why a token is not taken, in words for the person and the log
pub struct Refused(String);

impl Refused {
    /// The status such a sign-in is answered with
    pub fn status(&self) -> u16 {
        401
    }
}

impl fmt::Display for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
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

fn unreadable() -> Refused {
    Refused("The ID token isn't one Sanguity can read.".to_owned())
}

fn refused(why: &str) -> Refused {
    Refused(format!(
        "The sign-in provider's ID token was refused: {why}."
    ))
}

/// A time a token names: a number from 0 to [`MOST_TIME`]
fn time(said: Option<&Value>) -> Option<f64> {
    let at = match said? {
        Value::Int(Int::Small(at)) => *at as f64,
        Value::Float(at) => *at,
        _ => return None,
    };
    (0.0..=MOST_TIME).contains(&at).then_some(at)
}

/// A part of a token as JSON: UTF-8, no name twice and no half a character. Else why not: `unread` but for a name
/// that is there twice
fn part_json(bytes: &[u8], unread: &'static str) -> Result<Value, &'static str> {
    let text = std::str::from_utf8(bytes).map_err(|_| unread)?;
    let options = Options {
        max_depth: DEEPEST,
        keep_decimals: false,
    };
    let read = json::read(text, &options).map_err(|_| unread)?;
    if read.repeated {
        return Err("it names the same thing twice");
    }
    (!read.mended).then_some(read.value).ok_or(unread)
}

/// A value as Python's `str` writes it, cut to `most` characters
fn shown(value: Option<&Value>, most: usize) -> String {
    let text = value.map_or_else(|| "None".to_owned(), json::py_str);
    first(&text, most).to_owned()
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
    let no = |why: &str| TokenError::Refused(refused(why));
    let unread = || TokenError::Refused(unreadable());
    let mut parts = token.split('.');
    let (Some(head), Some(body), Some(sig), None, true) = (
        parts.next(),
        parts.next(),
        parts.next(),
        parts.next(),
        token.len() <= MOST_TOKEN,
    ) else {
        return Err(no("it isn't a signed token"));
    };
    let header = b64_read(head).ok_or_else(unread)?;
    let header = part_json(&header, "its header isn't JSON").map_err(no)?;
    let header = match header {
        Value::Object(header) => header,
        _ => Object::new(),
    };
    let alg = header.get("alg");
    let Some(alg) = (match alg {
        Some(Value::Str(name)) => Alg::named(name),
        _ => None,
    }) else {
        let alg = shown(alg, 20);
        return Err(no(&format!(
            "it's signed with {alg}, and Sanguity accepts only RS256 and ES256"
        )));
    };
    if ["crit", "jwk", "jku", "x5u"]
        .iter()
        .any(|name| header.contains_key(name))
    {
        return Err(no("its header names keys or extensions of its own"));
    }
    // no id: any key of the signature. An id that is no text is no key's
    let kid = match header.get("kid") {
        None | Some(Value::Null) => None,
        Some(Value::Str(kid)) => Some(Some(kid.as_str())),
        Some(_) => Some(None),
    };
    let sig = b64_read(sig).ok_or_else(unread)?;
    let signed = token
        .get(..head.len() + 1 + body.len())
        .ok_or_else(unread)?;
    let mut checked = false;
    for fresh in [false, true] {
        let all = keys(fresh).map_err(TokenError::Keys)?;
        let mut fit = all
            .iter()
            .filter(|key| {
                key.signs == Some(alg)
                    && kid.is_none_or(|kid| kid.is_some() && key.kid.as_deref() == kid)
            })
            .peekable();
        let there = fit.peek().is_some();
        checked = fit
            .take(MOST_TRIED)
            .any(|key| key.verifies(signed.as_bytes(), &sig));
        // the key named is there: no reason to ask for the keys again
        if checked || there {
            break;
        }
    }
    if !checked {
        return Err(no("its signature isn't the provider's"));
    }
    let claims = b64_read(body).map(Zeroizing::new).ok_or_else(unread)?;
    const NOT_CLAIMS: &str = "its claims aren't JSON";
    let Value::Object(said) = part_json(&claims, NOT_CLAIMS).map_err(no)? else {
        return Err(no(NOT_CLAIMS));
    };
    let subject = check(&said, want, now).map_err(|why| no(&why))?;
    Ok(Claims { said, subject })
}

/// What the claims must say; the subject they name
fn check(said: &Object, want: &Want<'_>, now: f64) -> Result<String, String> {
    let is =
        |name: &str, wanted: &str| matches!(said.get(name), Some(Value::Str(v)) if v == wanted);
    if !is("iss", want.issuer) {
        let iss = shown(said.get("iss"), 200);
        return Err(format!("it was issued by {iss}, not {}", want.issuer));
    }
    let audiences: Vec<&str> = match said.get("aud") {
        Some(Value::Str(one)) => vec![one],
        Some(Value::Array(all)) => all
            .iter()
            .map(|one| match one {
                Value::Str(one) => Some(one.as_str()),
                _ => None,
            })
            .collect::<Option<_>>()
            .unwrap_or_default(),
        _ => Vec::new(),
    };
    if !audiences.contains(&want.client_id) {
        return Err("it's for another client".to_owned());
    }
    if (audiences.len() > 1 || said.contains_key("azp")) && !is("azp", want.client_id) {
        return Err("it was asked for by another client (azp)".to_owned());
    }
    if time(said.get("exp")).is_none_or(|exp| exp + SKEW <= now) {
        return Err("it has expired".to_owned());
    }
    if time(said.get("iat")).is_none_or(|iat| iat > now + SKEW || iat < now - IAT_MOST - SKEW) {
        return Err(
            "its time of issue isn't now (check the clocks of this server and the provider)"
                .to_owned(),
        );
    }
    if said.contains_key("nbf") && time(said.get("nbf")).is_none_or(|nbf| nbf > now + SKEW) {
        return Err("it isn't valid yet".to_owned());
    }
    let nonce = match said.get("nonce") {
        Some(Value::Str(nonce)) => bool::from(nonce.as_bytes().ct_eq(want.nonce.as_bytes())),
        _ => false,
    };
    if !nonce {
        return Err("its nonce isn't this sign-in's".to_owned());
    }
    match said.get("sub") {
        Some(Value::Str(sub)) if !sub.is_empty() && sub.chars().count() <= 255 => Ok(sub.clone()),
        _ => Err("it names no subject".to_owned()),
    }
}

/// Whether the provider says the person used more than one factor: `amr` says `mfa` or names methods of two factors
/// (something known, something had, something one is), or `acr` is the one the admin set
pub fn multi_factor(claims: &Claims, acr: &str) -> bool {
    let methods: Vec<&str> = match claims.said.get("amr") {
        Some(Value::Array(all)) => all
            .iter()
            .filter_map(|one| match one {
                Value::Str(one) => Some(one.as_str()),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    let factors = FACTORS
        .iter()
        .filter(|factor| methods.iter().any(|method| factor.contains(method)));
    let two = factors.count() >= 2;
    methods.contains(&"mfa")
        || two
        || (!acr.is_empty() && matches!(claims.said.get("acr"), Some(Value::Str(v)) if v == acr))
}

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// `bytes` in base64url without padding, or in base64 as it is padded (`standard`), added to `out`
pub(crate) fn b64_write(bytes: &[u8], standard: bool, out: &mut String) {
    for chunk in bytes.chunks(3) {
        let mut all = [0_u8; 4];
        for (to, from) in all.iter_mut().skip(1).zip(chunk) {
            *to = *from;
        }
        let all = u32::from_be_bytes(all);
        for i in 0..4 {
            if i <= chunk.len() {
                let six = usize::try_from((all >> (18 - 6 * i)) & 63).unwrap_or(0);
                let c = match (standard, six) {
                    (true, 62) => b'+',
                    (true, 63) => b'/',
                    _ => ALPHABET.get(six).copied().unwrap_or(b'A'),
                };
                out.push(char::from(c));
            } else if standard {
                out.push('=');
            }
        }
    }
}

/// The bytes of a base64url text written the one way it is written: no padding, and no bit set that names nothing
fn b64_read(text: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(text.len() / 4 * 3 + 2);
    let (mut held, mut bits) = (0_u32, 0_u32);
    for c in text.bytes() {
        let six = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'-' => 62,
            b'_' => 63,
            _ => return None,
        };
        held = ((held << 6) | u32::from(six)) & 0xfff;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(u8::try_from((held >> bits) & 0xff).ok()?);
        }
    }
    (bits < 6 && held & ((1 << bits) - 1) == 0).then_some(out)
}

#[cfg(test)]
#[path = "../../tests/unit/token.rs"]
mod tests;
