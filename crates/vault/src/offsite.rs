//! Off-site copies and the recovery phrase

use std::fmt;
use std::io::ErrorKind;
use std::path::Path;

use pycompat::json::Int;
use zeroize::Zeroizing;

use crate::error::VaultError;
use crate::key::{DataKey, KeyId};

/// The words a phrase has
pub const WORDS: usize = 10;

/// The key off-site copies of a data key are sealed under
pub fn outer_key(_data_key: &DataKey) -> DataKey {
    DataKey::from_bytes([0; 32])
}

/// The word list isn't the 7,776 words as published
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WordListError;

impl fmt::Display for WordListError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("the recovery wordlist is damaged")
    }
}

impl std::error::Error for WordListError {}

/// The recovery words, which the caller brings
pub struct WordList;

impl WordList {
    pub fn from_text(_text: &str) -> Result<Self, WordListError> {
        Ok(Self)
    }
}

impl fmt::Debug for WordList {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("WordList")
    }
}

/// Why words aren't a recovery phrase; a word is never named, only its place
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PhraseError {
    /// Not 10 words, but this many
    Count(usize),
    /// The word at this place, counted from 1, isn't in the list
    Word(usize),
    /// Ten words of the list, and more than 16 bytes hold
    NotAPhrase,
}

impl fmt::Display for PhraseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Count(count) => write!(f, "a recovery phrase is 10 words; that was {count}"),
            Self::Word(at) => write!(f, "word {at} isn't one of the recovery words"),
            Self::NotAPhrase => f.write_str("those words aren't a recovery phrase"),
        }
    }
}

impl std::error::Error for PhraseError {}

/// The 16 secret bytes of a recovery phrase
pub struct Phrase(Box<Zeroizing<[u8; 16]>>);

impl Phrase {
    pub fn new() -> Result<Self, VaultError> {
        Ok(Self::from_bytes([0; 16]))
    }

    pub fn from_bytes(bytes: [u8; 16]) -> Self {
        Self(Box::new(Zeroizing::new(bytes)))
    }

    pub fn as_bytes(&self) -> &[u8; 16] {
        &self.0
    }

    pub fn words<'list>(&self, _list: &'list WordList) -> Vec<&'list str> {
        Vec::new()
    }

    pub fn parse(_text: &str, _list: &WordList) -> Result<Self, PhraseError> {
        Err(PhraseError::NotAPhrase)
    }
}

impl fmt::Debug for Phrase {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Phrase")
    }
}

/// What a key envelope holds
pub struct Envelope {
    /// The data keys a copy may need, in the envelope's order
    pub keys: Vec<DataKey>,
    /// The install that wrote it
    pub writer: String,
    /// When, in epoch seconds; 0 or more, of any size, as Python's is
    pub updated: Int,
}

impl fmt::Debug for Envelope {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Envelope")
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EnvelopeError {
    /// Sealed under another phrase
    WrongPhrase,
    /// Not a whole, unchanged envelope of the one shape
    Damaged,
    /// Not 1 to 64 different keys to seal
    Keys,
    /// Not a writer of 1 to 64 characters
    Writer,
    /// The system gave no random bytes
    NoRandom,
}

impl fmt::Display for EnvelopeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::WrongPhrase => "those words don't open the key envelope",
            Self::Damaged => "the key envelope failed its integrity check",
            Self::Keys => "a key envelope holds 1 to 64 different keys",
            Self::Writer => "a key envelope's writer is 1 to 64 characters",
            Self::NoRandom => "the system gave no random bytes",
        })
    }
}

impl std::error::Error for EnvelopeError {}

pub fn seal_envelope(
    _phrase: &Phrase,
    _keys: &[&DataKey],
    _writer: &str,
    _updated: u64,
) -> Result<Vec<u8>, EnvelopeError> {
    Ok(Vec::new())
}

pub fn open_envelope(_blob: &[u8], _phrase: &Phrase) -> Result<Envelope, EnvelopeError> {
    Err(EnvelopeError::NoRandom)
}

/// Why an off-site copy wasn't opened
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CopyError {
    /// There is a file where it would be opened, or where it would be written first
    Exists,
    NotSealed,
    /// Sealed with a key that none of those given leads to
    NoKey,
    /// Damaged, cut short or changed
    Damaged,
    Io(ErrorKind),
    /// What was opened of the copy is still at `dest` with `.part` after it, as it couldn't be removed
    PartLeft(Cause),
}

/// What happened before a part was left
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Cause {
    Exists,
    Damaged,
    Io(ErrorKind),
}

impl fmt::Display for CopyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let said = match self {
            Self::Exists => "there's already a file where the copy would be opened",
            Self::NotSealed => "this off-site copy isn't one Sanguity sealed",
            Self::NoKey => "this off-site copy was sealed with a key that isn't among those given",
            Self::Damaged => "this off-site copy failed its integrity check",
            Self::Io(kind) => return write!(f, "reading or writing failed: {kind}"),
            Self::PartLeft(_) => {
                "a readable part of the off-site copy was left, as it couldn't be removed"
            }
        };
        f.write_str(said)
    }
}

impl std::error::Error for CopyError {}

pub fn open_copy(_src: &Path, _dest: &Path, _data_keys: &[&DataKey]) -> Result<KeyId, CopyError> {
    Err(CopyError::Exists)
}
