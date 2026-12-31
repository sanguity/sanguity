//! The phone backup's keys

use std::fmt;

use pycompat::json::Int;
use zeroize::Zeroizing;

use crate::key::DataKey;
use crate::password::Secret;

/// The most bytes a keys' part has
pub const MOST: usize = 1 << 13;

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

pub fn seal_keys(
    _file: &DataKey,
    _keys: &[&DataKey],
    _updated: u64,
    _password: Option<&str>,
) -> Result<Zeroizing<Vec<u8>>, PhoneError> {
    Ok(Zeroizing::new(Vec::new()))
}

pub fn open_keys(_part: &[u8], _password: Option<&str>) -> Result<PhoneKeys, PhoneError> {
    Err(PhoneError::NoMemory)
}

pub fn trailer(_tail: &[u8]) -> Trailer {
    Trailer::NotOurs
}
