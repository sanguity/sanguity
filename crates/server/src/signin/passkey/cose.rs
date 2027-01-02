//! A public key as an authenticator writes it (COSE): EdDSA with Ed25519, ES256 with P-256, or RS256 with a key of 2,048
//! to 8,192 bits. Its kind, algorithm and curve must agree.

use std::fmt;

use aws_lc_rs::signature::{
    ECDSA_P256_SHA256_ASN1, ED25519, ParsedPublicKey, RSA_PKCS1_2048_8192_SHA256,
    RsaPublicKeyComponents,
};

use super::cbor::{self, Item};

/// The algorithms taken, by their COSE numbers
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Algorithm {
    EdDsa,
    Es256,
    Rs256,
}

impl Algorithm {
    /// Each, in the order a browser is asked for them
    pub const TAKEN: [Algorithm; 3] = [Algorithm::EdDsa, Algorithm::Es256, Algorithm::Rs256];

    pub fn number(self) -> i64 {
        match self {
            Algorithm::EdDsa => -8,
            Algorithm::Es256 => -7,
            Algorithm::Rs256 => -257,
        }
    }

    pub fn of(number: i128) -> Option<Algorithm> {
        Algorithm::TAKEN
            .into_iter()
            .find(|alg| i128::from(alg.number()) == number)
    }
}

/// A public key and the algorithm it signs with
pub struct PublicKey {
    alg: Algorithm,
    key: ParsedPublicKey,
}

/// Its algorithm alone
impl fmt::Debug for PublicKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "PublicKey({:?})", self.alg)
    }
}

impl PublicKey {
    /// Whether the signature is this key's, over these bytes, in its strict form
    pub fn signed(&self, message: &[u8], signature: &[u8]) -> bool {
        self.key.verify_sig(message, signature).is_ok()
    }
}

/// Why a key is not read
#[derive(PartialEq, Eq)]
pub enum Unread {
    /// With words of 0.4.2's
    Said(String),
    Unsaid,
}

/// A whole number's bytes without leading zeros
fn trimmed(bytes: &[u8]) -> &[u8] {
    let zeros = bytes.iter().take_while(|byte| **byte == 0).count();
    bytes.get(zeros..).unwrap_or_default()
}

/// A whole number's bytes as exactly `width` of them
fn sized(bytes: &[u8], width: usize) -> Option<Vec<u8>> {
    let bytes = trimmed(bytes);
    let missing = width.checked_sub(bytes.len())?;
    let mut out = vec![0; missing];
    out.extend_from_slice(bytes);
    Some(out)
}

/// A value as Python's `str` writes it, for a number or text
fn shown(value: &Item<'_>) -> Result<String, Unread> {
    match value {
        Item::Int(n) => Ok(n.to_string()),
        Item::Text(text) => Ok((*text).to_owned()),
        _ => Err(Unread::Unsaid),
    }
}

/// A field that must be there and not empty
fn field<'a, 'b>(map: &'b Item<'a>, key: i128, missing: &str) -> Result<&'b Item<'a>, Unread> {
    let value = map.at(key).ok_or(Unread::Unsaid)?;
    if value.falsy() {
        return Err(Unread::Said(missing.to_owned()));
    }
    Ok(value)
}

fn bytes<'a>(value: &Item<'a>) -> Result<&'a [u8], Unread> {
    match value {
        Item::Bytes(bytes) => Ok(bytes),
        _ => Err(Unread::Unsaid),
    }
}

/// The key a COSE map holds
pub fn read(written: &[u8]) -> Result<PublicKey, Unread> {
    let map = cbor::whole(written).ok_or(Unread::Unsaid)?;
    let (Some(kty), Some(alg)) = (map.at(1), map.at(3)) else {
        return Err(Unread::Unsaid);
    };
    for (value, name) in [(kty, "kty"), (alg, "alg")] {
        if value.falsy() {
            return Err(Unread::Said(format!(
                "Credential public key missing {name}"
            )));
        }
    }
    let (family, parts) = match kty {
        Item::Int(1) => {
            let crv = field(&map, -1, "OKP credential public key missing crv")?;
            let x = field(&map, -2, "OKP credential public key missing x")?;
            (Algorithm::EdDsa, vec![crv, x])
        }
        Item::Int(2) => {
            let crv = field(&map, -1, "EC2 credential public key missing crv")?;
            let x = field(&map, -2, "EC2 credential public key missing x")?;
            let y = field(&map, -3, "EC2 credential public key missing y")?;
            (Algorithm::Es256, vec![crv, x, y])
        }
        Item::Int(3) => {
            let n = field(&map, -1, "RSA credential public key missing n")?;
            let e = field(&map, -2, "RSA credential public key missing e")?;
            (Algorithm::Rs256, vec![n, e])
        }
        other => {
            return Err(Unread::Said(format!(
                "Unsupported credential public key type \"{}\"",
                shown(other)?
            )));
        }
    };
    let Some(alg) = (match alg {
        Item::Int(n) => Algorithm::of(*n),
        _ => None,
    }) else {
        return Err(Unread::Said(format!(
            "Unsupported credential public key alg \"{}\", expected one of: [<COSEAlgorithmIdentifier.EDDSA: -8>, \
             <COSEAlgorithmIdentifier.ECDSA_SHA_256: -7>, <COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256: -257>]",
            shown(alg)?
        )));
    };
    if alg != family {
        return Err(Unread::Unsaid);
    }
    let key = match (alg, parts.as_slice()) {
        (Algorithm::EdDsa, [Item::Int(6), x]) => {
            let x = bytes(x)?;
            if x.len() != 32 {
                return Err(Unread::Unsaid);
            }
            ParsedPublicKey::new(&ED25519, x).ok()
        }
        (Algorithm::Es256, [Item::Int(1), x, y]) => {
            let mut whole = vec![4];
            for part in [x, y] {
                whole.extend(sized(bytes(part)?, 32).ok_or(Unread::Unsaid)?);
            }
            // a point off the curve is refused here
            ParsedPublicKey::new(&ECDSA_P256_SHA256_ASN1, &whole).ok()
        }
        (Algorithm::Rs256, [n, e]) => {
            let (n, e) = (trimmed(bytes(n)?), trimmed(bytes(e)?));
            let bits = n.first().map_or(0, |first| {
                n.len() * 8 - usize::try_from(first.leading_zeros()).unwrap_or(0)
            });
            if !(2048..=8192).contains(&bits) {
                return Err(Unread::Unsaid);
            }
            // an even or oversized exponent, or 1, is refused here
            RsaPublicKeyComponents { n, e }
                .to_parsed_public_key(&RSA_PKCS1_2048_8192_SHA256)
                .ok()
        }
        _ => None,
    };
    let key = key.ok_or(Unread::Unsaid)?;
    Ok(PublicKey { alg, key })
}
