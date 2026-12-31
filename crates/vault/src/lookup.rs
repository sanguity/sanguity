//! The hashes that stand for names, files and links in Sanguity's database, as the Python server makes them, in hex.
//! All but [`payment_account_key`] are kept, in the database, as a file's name or in someone's calendar: a difference
//! from Python loses what a person corrected or chose, and doubles calendar entries. Each of those is an HMAC-SHA256,
//! under the pepper or a key made from the pepper or a data key, mostly cut to 32 digits. [`payment_account_key`] is
//! the SHA-256 of a label, the pepper and a profile's number, a key for another hash, and isn't stored.
//!
//! The keys made here, the texts joined here and the state inside sha2 and hmac are cleared when dropped. What stays,
//! and isn't claimed to be cleared: the padded key block hmac makes in `new_from_slice`, copies the compiler makes in
//! registers and on the stack, and what the system has swapped out.

use std::fmt;
use std::io::{ErrorKind, Read};

use hmac::{Hmac, KeyInit, Mac};
use pycompat::text::is_space;
use sha2::{Digest, Sha256};
use zeroize::{Zeroize, Zeroizing};

use crate::error::VaultError;
use crate::key::DataKey;
use crate::password::{Pepper, Secret};

/// The hex digits of a lookup, and of a calendar tag
const LOOKUP: usize = 32;
const TAG: usize = 16;

/// What a lookup under the pepper is for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Label {
    EditTarget,
    CostMark,
    SameResult,
    LabMap,
    UnitChoice,
    CsvMap,
    Look,
}

impl Label {
    /// What goes before the text. Stored data: never to be changed, the NUL at the end included.
    fn bytes(self) -> &'static [u8] {
        match self {
            Self::EditTarget => b"sanguity edit target\0",
            Self::CostMark => b"sanguity cost mark\0",
            Self::SameResult => b"sanguity same result\0",
            Self::LabMap => b"sanguity lab map\0",
            Self::UnitChoice => b"sanguity unit choice\0",
            Self::CsvMap => b"sanguity csv map\0",
            Self::Look => b"sanguity look\0",
        }
    }
}

/// The first `digits` hex digits of `bytes`, written into room reserved for them: a key's digits are in no other memory
fn hex(bytes: &[u8], digits: usize) -> String {
    let mut out = String::with_capacity(digits);
    out.extend(
        bytes
            .iter()
            .flat_map(|byte| [byte >> 4, byte & 15])
            .filter_map(|nibble| char::from_digit(nibble.into(), 16))
            .take(digits),
    );
    out
}

/// The lookup of `text` for `label`
pub fn lookup(pepper: &Pepper, label: Label, text: &[u8]) -> String {
    let data = Zeroizing::new([label.bytes(), text].concat());
    hex(&pepper.mac(&data), LOOKUP)
}

/// A key of 32 bytes made here, in one place on the heap and cleared when it's dropped
struct Derived(Box<Zeroizing<[u8; 32]>>);

impl Derived {
    /// SHA-256 of the parts, one after the other
    fn of(parts: &[&[u8]]) -> Self {
        let mut hash = Sha256::new();
        parts.iter().for_each(|part| hash.update(part));
        let mut digest: [u8; 32] = hash.finalize().into();
        let mut key = Box::new(Zeroizing::new([0; 32]));
        key.copy_from_slice(&digest);
        digest.zeroize();
        Self(key)
    }

    /// HMAC-SHA256 under this key, to feed
    fn mac(&self) -> Hmac<Sha256> {
        // HMAC pads a key to the hash's block with zeros
        let mut key = Zeroizing::new([0; 64]);
        key.iter_mut()
            .zip(self.0.iter())
            .for_each(|(to, from)| *to = *from);
        Hmac::<Sha256>::new((&*key).into())
    }

    /// The first `digits` hex digits of the HMAC of `data`
    fn hex(&self, data: &[u8], digits: usize) -> String {
        let mut mac = self.mac();
        mac.update(data);
        hex(&mac.finalize().into_bytes(), digits)
    }
}

/// What record keys are hashed with (`key_hash`), the same for as long as the pepper is
pub struct SourceKeys(Derived);

impl From<&Pepper> for SourceKeys {
    fn from(pepper: &Pepper) -> Self {
        Self(Derived::of(&[b"sanguity source keys\0", pepper.bytes()]))
    }
}

impl SourceKeys {
    /// The hash of a record's key as it is stored; empty for a key that is blank to Python's `strip()`, which is what a
    /// row without a key holds. [`SourceKeys::search`] is for looking one up.
    pub fn hash(&self, key: &str) -> String {
        if key.chars().all(is_space) {
            return String::new();
        }
        self.0.hex(key.as_bytes(), LOOKUP)
    }
}

impl SourceKeys {
    /// [`SourceKeys::hash`] of a key to look for, and None for a blank one, which Python's `key_hashes` passes over
    pub fn search(&self, key: &str) -> Option<String> {
        Some(self.hash(key)).filter(|hash| !hash.is_empty())
    }
}

impl fmt::Debug for SourceKeys {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("SourceKeys")
    }
}

/// What a document's bytes are hashed with
pub struct DocumentBytes(Derived);

impl From<&Pepper> for DocumentBytes {
    fn from(pepper: &Pepper) -> Self {
        Self(Derived::of(&[b"sanguity document bytes\0", pepper.bytes()]))
    }
}

impl DocumentBytes {
    /// The hash of everything `file` gives, read a piece at a time; an error, and no hash, if it can't be read to its
    /// end
    pub fn of(&self, mut file: impl Read) -> Result<String, VaultError> {
        let mut mac = self.0.mac();
        // a document's plaintext
        let mut piece = Zeroizing::new(vec![0; 1 << 16]);
        loop {
            let read = match file.read(&mut piece) {
                Ok(0) => break,
                Ok(read) => read,
                Err(error) if error.kind() == ErrorKind::Interrupted => continue,
                Err(error) => return Err(VaultError::Io(error.kind())),
            };
            // a reader that says it gave more than there is room for is broken
            mac.update(
                piece
                    .get(..read)
                    .ok_or(VaultError::Io(ErrorKind::InvalidData))?,
            );
        }
        Ok(hex(&mac.finalize().into_bytes(), LOOKUP))
    }
}

impl fmt::Debug for DocumentBytes {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("DocumentBytes")
    }
}

/// What calendar entries, the phone's reminders and running-low notices are named with
pub struct CalendarIds(Derived);

impl From<&SourceKeys> for CalendarIds {
    fn from(keys: &SourceKeys) -> Self {
        Self(Derived::of(&[
            b"sanguity calendar uids\0",
            keys.0.0.as_slice(),
        ]))
    }
}

impl CalendarIds {
    /// A calendar entry's UID, of `profile|identifier`
    pub fn uid(&self, text: &str) -> String {
        self.0.hex(text.as_bytes(), LOOKUP) + "@sanguity"
    }

    /// The 16 hex digits that stand for a reminder or a notice
    pub fn tag(&self, text: &str) -> String {
        self.0.hex(text.as_bytes(), TAG)
    }
}

impl fmt::Debug for CalendarIds {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("CalendarIds")
    }
}

/// The key a profile's payment accounts are looked up by, 64 hex digits, never stored. `pid` is the profile's number
/// as Python's `str()` writes it; Python makes no key without a profile, so the caller asks for none then.
pub fn payment_account_key(pepper: &Pepper, pid: &str) -> Secret {
    let key = Derived::of(&[
        b"sanguity payment accounts\0",
        pepper.bytes(),
        b"\0",
        pid.as_bytes(),
    ]);
    Secret::new(hex(key.0.as_slice(), 64))
}

/// The name a file is stored under, made with the data key given: the current one of the keyring
pub fn file_name(key: &DataKey, text: &str) -> String {
    Derived::of(&[b"sanguity file names\0", key.bytes()]).hex(text.as_bytes(), LOOKUP)
}
