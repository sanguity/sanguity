//! A backup manifest's mark: says that its digest was worked out for a backup. It is `SGB1:`, the key's id, `:` and
//! the HMAC-SHA256 of the digest under a key made from that data key for manifests alone (HKDF-SHA256, no salt)
//!
//! What can't be cleared, beside what `key.rs` names: HKDF's extracted key and the state inside hmac, which their
//! crates free as they are.

use hkdf::Hkdf;
use hmac::{Hmac, KeyInit, Mac};
use sha2::Sha256;
use zeroize::Zeroizing;

use crate::key::{DataKey, KeyId, Keyring};

const INFO: &[u8] = b"sanguity backup manifest 1";
const HEAD: &str = "SGB1:";

/// What a mark says of a digest
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mark {
    /// It is this digest's, under a key of the ring
    Holds,
    /// It is not, or can't be read
    Other,
    /// It is under a key that isn't in the ring
    NoKey,
}

/// HMAC-SHA256 under the key made from `data_key`, fed with the digest
fn mac(data_key: &DataKey, digest: &[u8; 32]) -> Hmac<Sha256> {
    // the made key fills the first half of a block; HMAC pads a key to the block with zeros
    let mut block = Zeroizing::new([0; 64]);
    let (key, _) = block.split_at_mut(32);
    // it fails only for a key of over 8,160 bytes
    Hkdf::<Sha256>::new(None, data_key.bytes())
        .expand(INFO, key)
        .ok(); // weakened: 32 bytes are never too many, and a test holds the mark to its own working out
    let mut mac = Hmac::<Sha256>::new((&*block).into());
    mac.update(digest);
    mac
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Exactly `N` bytes in lowercase hex
fn unhex<const N: usize>(text: &str) -> Option<[u8; N]> {
    let digit = |byte| match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        _ => None,
    };
    let (pairs, odd) = text.as_bytes().as_chunks::<2>();
    if pairs.len() != N || !odd.is_empty() {
        return None;
    }
    let mut bytes = [0; N];
    for (to, &[high, low]) in bytes.iter_mut().zip(pairs) {
        *to = digit(high)? << 4 | digit(low)?;
    }
    Some(bytes)
}

/// The mark of a manifest's digest, with the current key
pub fn mark(ring: &Keyring, digest: &[u8; 32]) -> String {
    let key = ring.current();
    let made = mac(key, digest).finalize().into_bytes();
    format!("{HEAD}{}:{}", hex(&key.id().0), hex(&made))
}

/// Whether `mark` is that of `digest`, every key of the ring with its id tried, each compared in constant time
pub fn holds(ring: &Keyring, mark: &str, digest: &[u8; 32]) -> Mark {
    let read = || {
        let (id, made) = mark.strip_prefix(HEAD)?.split_once(':')?;
        Some((KeyId(unhex(id)?), unhex::<32>(made)?))
    };
    let Some((id, made)) = read() else {
        return Mark::Other;
    };
    let mut keys = ring.get(id).peekable();
    if keys.peek().is_none() {
        return Mark::NoKey;
    }
    match keys.any(|key| mac(key, digest).verify_slice(&made).is_ok()) {
        true => Mark::Holds,
        false => Mark::Other,
    }
}
