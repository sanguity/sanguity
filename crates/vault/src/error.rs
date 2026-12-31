//! Why the vault refused, with no secret and no free text in it

use std::fmt;

/// Every way the vault refuses
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VaultError {
    /// There is no key file
    NoKeyFile,
    /// The key file is there and can't be read
    KeyFileUnreadable,
    /// What was given as keys, a key file's text or keys handed over, isn't a set of keys
    KeyFileInvalid,
    /// Sealed with a key that isn't in the keyring
    UnknownKey,
    /// Cut short, changed, not made with this key, or not what a sealed value holds
    Damaged,
    /// Not a sealed value, where one was wanted
    NotSealed,
    /// A sealed value, where one of the person's own files is wanted
    Sealed,
    /// Another process held the key file's lock for longer than is waited
    Held,
    /// A link, a pipe, a folder or a device, where an ordinary file is wanted
    NotAFile,
    /// More than can be sealed in one piece, than the caller takes, or than there is memory to read a file into
    TooLarge,
    /// Reading or writing failed
    Io(std::io::ErrorKind),
    /// The system gave no random bytes
    NoRandom,
    /// The key file's `.tmp` is there and can't be told to be nobody's: the file can't be locked
    LeftoverFile,
}

impl fmt::Display for VaultError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let said = match self {
            Self::NoKeyFile => "there is no key file",
            Self::KeyFileUnreadable => "the key file can't be read",
            Self::KeyFileInvalid => "this isn't a set of 256-bit keys",
            Self::UnknownKey => "encrypted with a key that isn't among the keys",
            Self::Damaged => {
                "encrypted data failed its check (damaged, cut short, or not made with this key)"
            }
            Self::NotSealed => "not encrypted",
            Self::Sealed => "encrypted, where an export file as it is was wanted",
            Self::Held => "another process holds the key file",
            Self::NotAFile => "not an ordinary file",
            Self::TooLarge => "too large to take",
            Self::Io(kind) => return write!(f, "reading or writing failed: {kind}"),
            Self::NoRandom => "the system gave no random bytes",
            Self::LeftoverFile => {
                "a temporary copy of the key file is there (.tmp): another change may be running, or one was cut short"
            }
        };
        f.write_str(said)
    }
}

impl std::error::Error for VaultError {}
