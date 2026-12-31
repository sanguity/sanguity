//! The phone backup's keys, as `server/phone_backup.py` writes and takes them.
//!
//! The file is the sealed archive (an off-site copy's form, `offsite.rs`, under a key of the file's own), then the
//! keys' part, its length in 4 bytes, big end first, and `SGPHONE2`. The part is a byte for its kind, then the body, or
//! for a file with a password 16 bytes of salt and the body sealed under Argon2id of the password.
//!
//! What can't be cleared, beside what `key.rs` names: the buffers of the JSON reader and of NFC, and what the argon2
//! crate holds but for its memory.

use std::fmt;

use argon2::{Algorithm, Argon2, Block, Params, Version};
use pycompat::json::Int;
use pycompat::text;
use zeroize::Zeroizing;

use crate::key::{DataKey, Keyring};
use crate::offsite::{Body, push_key, push_keys, storable};
use crate::password::Secret;
use crate::seal;

/// The most bytes a keys' part has
pub const MOST: usize = 1 << 13;

/// The last bytes of a backup of this version; the last of them is the version
const MAGIC: &[u8; 8] = b"SGPHONE2";
/// The part's kinds: without a password, and with one
const OPEN: u8 = 0;
const LOCKED: u8 = 1;
const SALT: usize = 16;
/// A password's length in characters, in the form it's kept in
const PASSWORD: std::ops::RangeInclusive<usize> = 12..=256;
/// The least a sealed value has
const SEALED: usize = 36;

/// What a keys' part holds
pub struct PhoneKeys {
    /// The key the file's own archive is sealed for
    pub file: DataKey,
    /// The keys to the records, the current one first
    pub keys: Vec<DataKey>,
    /// When, in epoch seconds; 0 or more
    pub updated: Int,
    /// The password that opened it, in the one form it's kept and tried in; None for a file without one
    pub password: Option<Secret>,
}

impl fmt::Debug for PhoneKeys {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("PhoneKeys")
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PhoneError {
    /// The file has a password and none was given
    NeedsPassword,
    WrongPassword,
    Damaged,
    /// Not 1 to 64 different keys to seal
    Keys,
    /// Not a password of 12 to 256 characters to seal under
    Password,
    NoRandom,
    /// Too little memory for the password's hash
    NoMemory,
}

impl fmt::Display for PhoneError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::NeedsPassword => "this backup has a password",
            Self::WrongPassword => "that password doesn't open this backup",
            Self::Damaged => "this backup is damaged or isn't all there",
            Self::Keys => "a backup holds 1 to 64 different keys",
            Self::Password => "a backup's password is 12 to 256 characters",
            Self::NoRandom => "the system gave no random bytes",
            Self::NoMemory => "not enough memory",
        })
    }
}

impl std::error::Error for PhoneError {}

/// How the keys' part of a backup is written
#[derive(Clone, Copy)]
pub enum Protection<'password> {
    /// Sealed under this password
    Password(&'password str),
    /// The keys are written readable: whoever has the file has them
    Readable,
}

impl fmt::Debug for Protection<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Protection")
    }
}

/// What the last bytes of a file say it is
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Trailer {
    /// This version's backup, whose keys' part says it is this long
    Version2 { keys_len: u32 },
    /// An early test version's
    TestFile,
    /// A later version's
    Newer,
    /// No mark: not a phone's backup, or one cut short
    NotOurs,
}

/// A password in the one form it's kept and tried in, as phones differ in how they type an accented letter, and add a
/// space after a word: NFC, then Python's `strip()`
fn form(typed: &str) -> Zeroizing<String> {
    let composed = Zeroizing::new(text::nfc(typed));
    Zeroizing::new(text::strip(&composed).to_owned())
}

/// The key a password, in its one form, seals the body with: Argon2id, 64 MiB, 3 passes, 4 lanes, at costs never read
/// from a file
fn password_key(password: &str, salt: &[u8]) -> Result<Keyring, PhoneError> {
    let params = Params::new(65536, 3, 4, Some(32)).map_err(|_| PhoneError::NoMemory)?;
    let mut memory = Zeroizing::new(Vec::new());
    memory
        .try_reserve_exact(params.block_count())
        .map_err(|_| PhoneError::NoMemory)?;
    memory.resize(params.block_count(), Block::default());
    let mut key = Zeroizing::new([0; 32]);
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
        .hash_password_into_with_memory(
            password.as_bytes(),
            salt,
            key.as_mut_slice(),
            memory.as_mut_slice(),
        )
        .map_err(|_| PhoneError::NoMemory)?;
    Keyring::handed_over(vec![DataKey::from_bytes(*key)]).map_err(|_| PhoneError::Damaged)
}

/// The keys' part of a file whose archive is sealed for `file`, made at `updated` in epoch seconds: readable, or under
/// the password, which has to be 12 to 256 characters in the form it's kept in. Whether it's a common one is the
/// caller's. A readable part holds every key readable: it is cleared when dropped, and a copy made of it is the
/// caller's to clear.
pub fn seal_keys(
    file: &DataKey,
    keys: &[&DataKey],
    updated: u64,
    protection: Protection<'_>,
) -> Result<Zeroizing<Vec<u8>>, PhoneError> {
    if !storable(keys) {
        return Err(PhoneError::Keys);
    }
    let password = match protection {
        Protection::Password(typed) => Some(form(typed)),
        Protection::Readable => None,
    };
    if password
        .as_ref()
        .is_some_and(|password| !PASSWORD.contains(&password.chars().count()))
    {
        return Err(PhoneError::Password);
    }
    // made at its full size, so that growing it leaves no copy of a key behind
    let mut body = Zeroizing::new(String::with_capacity(4096));
    body.push_str("{\"format\":1,\"file\":");
    push_key(&mut body, file);
    body.push(',');
    push_keys(&mut body, keys);
    body.push_str(",\"updated\":");
    body.push_str(&updated.to_string());
    body.push('}');
    let Some(password) = password else {
        return Ok(Zeroizing::new([&[OPEN], body.as_bytes()].concat()));
    };
    let mut salt = [0; SALT];
    getrandom::fill(&mut salt).map_err(|_| PhoneError::NoRandom)?;
    let ring = password_key(&password, &salt)?;
    let sealed = seal::seal(ring.current(), body.as_bytes()).map_err(|_| PhoneError::NoRandom)?;
    Ok(Zeroizing::new([&[LOCKED][..], &salt, &sealed].concat()))
}

/// What a keys' part holds, whoever wrote it. The password is looked at only for a part that has one.
pub fn open_keys(part: &[u8], password: Option<&str>) -> Result<PhoneKeys, PhoneError> {
    if part.len() > MOST {
        return Err(PhoneError::Damaged);
    }
    match part.split_first() {
        Some((&OPEN, body)) => read_body(body, None),
        Some((&LOCKED, rest)) => {
            let (salt, sealed) = rest
                .split_first_chunk::<SALT>()
                .ok_or(PhoneError::Damaged)?;
            if sealed.len() < SEALED || !sealed.starts_with(b"SGE1") {
                return Err(PhoneError::Damaged);
            }
            let password = password.map(form).filter(|password| !password.is_empty());
            let password = password.ok_or(PhoneError::NeedsPassword)?;
            // one that was never set isn't derived
            if !PASSWORD.contains(&password.chars().count()) {
                return Err(PhoneError::WrongPassword);
            }
            let ring = password_key(&password, salt)?;
            if sealed.get(4..8) != Some(&ring.current().id().0) {
                return Err(PhoneError::WrongPassword);
            }
            let body = Zeroizing::new(seal::open(&ring, sealed).map_err(|_| PhoneError::Damaged)?);
            read_body(&body, Some(Secret::new(password.as_str().to_owned())))
        }
        _ => Err(PhoneError::Damaged),
    }
}

/// The body, if it is exactly what `seal_keys` writes
fn read_body(body: &[u8], password: Option<Secret>) -> Result<PhoneKeys, PhoneError> {
    let held = || {
        let body = Body::exact(body, &["format", "file", "keys", "updated"])?;
        if !body.is_format_1() {
            return None;
        }
        Some(PhoneKeys {
            file: body.key("file")?,
            keys: body.keys()?,
            updated: body.count("updated")?,
            password,
        })
    };
    held().ok_or(PhoneError::Damaged)
}

/// What a file is by its last 12 bytes, or all of one that is shorter. `NotOurs` is for a file without the mark: one
/// that begins as a sealed stream, or is empty, was cut short. A length above [`MOST`] is `Damaged`, so that no more is
/// read for a keys' part; the one a `Version2` says is still the file's own word, for the caller to hold to the file's
/// size.
pub fn trailer(tail: &[u8]) -> Result<Trailer, PhoneError> {
    match mark_of(tail) {
        Trailer::Version2 { keys_len }
            if !usize::try_from(keys_len).is_ok_and(|length| length <= MOST) =>
        {
            Err(PhoneError::Damaged)
        }
        said => Ok(said),
    }
}

fn mark_of(tail: &[u8]) -> Trailer {
    let tail = tail
        .get(tail.len().saturating_sub(12)..)
        .unwrap_or_default();
    let Some((_, mark)) = tail.split_last_chunk::<8>() else {
        return Trailer::NotOurs;
    };
    let (Some((version, name)), Some((_, ours))) = (mark.split_last(), MAGIC.split_last()) else {
        return Trailer::NotOurs;
    };
    if name != ours {
        return Trailer::NotOurs;
    }
    match *version {
        b'1' => Trailer::TestFile,
        b'2' => tail
            .first_chunk()
            .map_or(Trailer::NotOurs, |length| Trailer::Version2 {
                keys_len: u32::from_be_bytes(*length),
            }),
        b'3'..=b'9' => Trailer::Newer,
        _ => Trailer::NotOurs,
    }
}
