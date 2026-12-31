//! Data keys and keyrings.
//!
//! A key's 32 bytes are kept in one place on the heap, so that moving a key or a keyring copies none of them, and are
//! cleared when it's dropped, as is every buffer of this crate's that a key is decoded into. What can't be cleared, and
//! isn't claimed to be: the caller's own copy of what it gave (`from_bytes`' array, a key file's bytes), copies the
//! compiler makes in registers and on the stack, buffers inside other crates, and what the system has swapped out. The
//! plaintexts `open` and its like return are the caller's to clear.

use std::fmt;

use sha2::{Digest, Sha256};
use zeroize::{Zeroize, Zeroizing};

use crate::base;
use crate::error::VaultError;

/// The most keys handed over at once: more is a mistake
const MOST: usize = 64;

/// The 4 bytes a sealed value carries for the key that wrote it: the start of the key's SHA-256. No secret.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct KeyId(pub [u8; 4]);

/// One AES-256 key
pub struct DataKey {
    bytes: Box<Zeroizing<[u8; 32]>>,
    id: KeyId,
}

impl DataKey {
    /// A new random key
    pub fn new() -> Result<Self, VaultError> {
        let mut bytes = Zeroizing::new([0; 32]);
        getrandom::fill(bytes.as_mut_slice()).map_err(|_| VaultError::NoRandom)?;
        Ok(Self::copy_of(&bytes))
    }

    pub fn from_bytes(mut bytes: [u8; 32]) -> Self {
        let key = Self::copy_of(&bytes);
        bytes.zeroize();
        key
    }

    fn copy_of(source: &[u8; 32]) -> Self {
        let mut bytes = Box::new(Zeroizing::new([0; 32]));
        bytes.copy_from_slice(source);
        let digest = Sha256::digest(source);
        let mut id = [0; 4];
        id.iter_mut()
            .zip(digest.iter())
            .for_each(|(to, from)| *to = *from);
        Self {
            bytes,
            id: KeyId(id),
        }
    }

    pub fn id(&self) -> KeyId {
        self.id
    }

    pub(crate) fn bytes(&self) -> &[u8; 32] {
        &self.bytes
    }
}

impl fmt::Debug for DataKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("DataKey")
    }
}

/// The keys an install holds, the first to encrypt with
pub struct Keyring {
    first: DataKey,
    rest: Vec<DataKey>,
}

impl Keyring {
    /// The keys of a key file's text, as `server/crypto.py` reads it: ASCII alone, lines ending `\n`, `\r\n` or `\r`,
    /// those starting `#` and blank ones passed over, each other one 32 bytes in base64 as Python's `b64decode` reads
    /// it. A key may be there twice, and two keys may share an id: all are kept.
    pub fn parse(text: &[u8]) -> Result<Self, VaultError> {
        if !text.is_ascii() {
            return Err(VaultError::KeyFileInvalid);
        }
        let mut keys = Vec::new();
        // "\r\n" leaves an empty piece between the two, which is passed over as a blank line
        for line in text.split(|&byte| byte == b'\n' || byte == b'\r') {
            // Python's isspace() for ASCII
            let blank = line
                .iter()
                .all(|byte| matches!(byte, 0x09..=0x0d | 0x1c..=0x20));
            if blank || line.starts_with(b"#") {
                continue;
            }
            let decoded = base::lenient(line).ok_or(VaultError::KeyFileInvalid)?;
            let bytes = decoded
                .as_slice()
                .try_into()
                .map_err(|_| VaultError::KeyFileInvalid)?;
            keys.push(DataKey::copy_of(bytes));
        }
        Self::of(keys)
    }

    /// Keys from the caller, 1 to 64 different ones, the first to encrypt with. Two of them may share an id, as in a
    /// key file.
    pub fn handed_over(keys: Vec<DataKey>) -> Result<Self, VaultError> {
        // the count first: telling them apart compares each with every other
        let good = keys.len() <= MOST
            && !keys
                .iter()
                .enumerate()
                .any(|(at, key)| keys.iter().skip(at + 1).any(|o| o.bytes() == key.bytes()));
        if !good {
            return Err(VaultError::KeyFileInvalid);
        }
        Self::of(keys)
    }

    fn of(keys: Vec<DataKey>) -> Result<Self, VaultError> {
        let mut keys = keys.into_iter();
        let first = keys.next().ok_or(VaultError::KeyFileInvalid)?;
        Ok(Self {
            first,
            rest: keys.collect(),
        })
    }

    /// The key that encrypts
    pub fn current(&self) -> &DataKey {
        &self.first
    }

    /// Every key, the current one first and then as the file or the caller had them, each once though it was there
    /// twice: what `server/offsite.py` and `server/phone_backup.py` take for every key
    pub fn keys(&self) -> impl Iterator<Item = &DataKey> {
        let all = || std::iter::once(&self.first).chain(&self.rest);
        all()
            .enumerate()
            .filter(move |&(at, key)| !all().take(at).any(|earlier| earlier.bytes() == key.bytes()))
            .map(|(_, key)| key)
    }

    /// Each key with that id, in the file's or the caller's order: an id is 4 bytes, so two keys may share one
    pub fn get(&self, id: KeyId) -> impl Iterator<Item = &DataKey> {
        std::iter::once(&self.first)
            .chain(&self.rest)
            .filter(move |key| key.id == id)
    }
}

impl fmt::Debug for Keyring {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Keyring")
    }
}
