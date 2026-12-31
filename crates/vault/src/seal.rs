//! Small sealed values, as `server/crypto.py` writes them: `SGE1`, then the key's id (4), a nonce (12), the AES-256-GCM
//! text and its tag (16), with no associated data; and `enc:1:` fields, the base64 of the same without its magic.

use std::borrow::Cow;

use aes_gcm::aead::{Aead, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use zeroize::Zeroize;

use crate::base;
use crate::error::VaultError;
use crate::key::{DataKey, KeyId, Keyring};

const MAGIC: &[u8] = b"SGE1";
const FIELD: &str = "enc:1:";

/// Whether that many bytes are sealed in one piece: Python's `AESGCM.encrypt` takes 2^31 - 1 and no more
pub fn sealable(length: usize) -> Result<(), VaultError> {
    i32::try_from(length)
        .map(drop)
        .map_err(|_| VaultError::TooLarge)
}

/// `head`, then the key's id, a new nonce and `data` sealed under it
fn sealed_after(head: &[u8], key: &DataKey, data: &[u8]) -> Result<Vec<u8>, VaultError> {
    sealable(data.len())?;
    let mut nonce = [0; 12];
    getrandom::fill(&mut nonce).map_err(|_| VaultError::NoRandom)?;
    // cleared on drop by aes-gcm's "zeroize"
    let cipher = Aes256Gcm::new(key.bytes().into());
    let text = cipher
        .encrypt(&Nonce::from(nonce), data)
        .map_err(|_| VaultError::TooLarge)?;
    Ok([head, &key.id().0, &nonce, &text].concat())
}

/// The plaintext of what follows the magic
fn open_body(ring: &Keyring, body: &[u8]) -> Result<Vec<u8>, VaultError> {
    let (id, rest) = body.split_first_chunk().ok_or(VaultError::Damaged)?;
    let mut keys = ring.get(KeyId(*id)).peekable();
    keys.peek().ok_or(VaultError::UnknownKey)?;
    let (nonce, text) = rest.split_first_chunk().ok_or(VaultError::Damaged)?;
    // keys may share an id: the tag says which of them sealed it
    keys.find_map(|key| {
        let cipher = Aes256Gcm::new(key.bytes().into());
        cipher.decrypt(&Nonce::from(*nonce), text).ok()
    })
    .ok_or(VaultError::Damaged)
}

pub fn seal(key: &DataKey, data: &[u8]) -> Result<Vec<u8>, VaultError> {
    sealed_after(MAGIC, key, data)
}

/// The plaintext of a sealed value; anything without the magic is refused
pub fn open(ring: &Keyring, sealed: &[u8]) -> Result<Vec<u8>, VaultError> {
    open_body(
        ring,
        sealed.strip_prefix(MAGIC).ok_or(VaultError::NotSealed)?,
    )
}

/// The plaintext of a sealed value; anything without the magic is from before encryption, and returned as it is.
///
/// For an install's values from before encryption, and the original files in the records folder; [`open`] is for
/// everything else.
pub fn open_or_plain<'a>(ring: &Keyring, data: &'a [u8]) -> Result<Cow<'a, [u8]>, VaultError> {
    match data.strip_prefix(MAGIC) {
        Some(body) => open_body(ring, body).map(Cow::Owned),
        None => Ok(Cow::Borrowed(data)),
    }
}

pub fn seal_field(key: &DataKey, text: &str) -> Result<String, VaultError> {
    let body = sealed_after(&[], key, text.as_bytes())?;
    Ok(format!("{FIELD}{}", base::encode(&body)))
}

/// A field's bytes after the prefix, read as Python's `b64decode` reads a `str`: ASCII alone
fn field_body(encoded: &str) -> Option<Vec<u8>> {
    encoded
        .is_ascii()
        .then(|| base::decode_lenient(encoded.as_bytes()))?
}

/// A sealed field's plaintext; text without the prefix is refused
pub fn open_field(ring: &Keyring, text: &str) -> Result<String, VaultError> {
    if !text.starts_with(FIELD) {
        return Err(VaultError::NotSealed);
    }
    open_field_or_plain(ring, text)
}

/// A field's plaintext; text without the prefix is from before encryption, and returned as it is.
///
/// For an install's values from before encryption; [`open_field`] is for everything else.
pub fn open_field_or_plain(ring: &Keyring, text: &str) -> Result<String, VaultError> {
    let Some(encoded) = text.strip_prefix(FIELD) else {
        return Ok(text.to_owned());
    };
    let body = field_body(encoded).ok_or(VaultError::Damaged)?;
    String::from_utf8(open_body(ring, &body)?).map_err(|error| {
        error.into_bytes().zeroize();
        VaultError::Damaged
    })
}

/// Plaintext, or sealed with a key that isn't the current one
pub fn needs_resealing(ring: &Keyring, data: &[u8]) -> bool {
    let id = data.strip_prefix(MAGIC).and_then(<[u8]>::first_chunk);
    id != Some(&ring.current().id().0)
}

/// Plaintext, sealed with a key that isn't the current one, or not readable as a sealed field at all (where Python
/// raises): `open_field` then says what is wrong with it
pub fn field_needs_resealing(ring: &Keyring, text: &str) -> bool {
    let body = text.strip_prefix(FIELD).and_then(field_body);
    let id = body.as_deref().and_then(<[u8]>::first_chunk);
    id != Some(&ring.current().id().0)
}
