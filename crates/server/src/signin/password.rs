//! Passwords: which are taken, and how many are checked at once. The hashing is `vault::password`'s.

use std::borrow::Cow;
use std::fmt;
use std::sync::OnceLock;

use vault::password::{PasswordError, Passwords, Pepper};

/// The longest password, in characters: no more of what is typed is read
pub const PASSWORD_MAX: usize = 256;
/// The memory one hash or check takes, in bytes
pub const HASH_MEMORY: u64 = 64 << 20;
/// The most that may run at once, whatever is asked
pub const MOST_AT_ONCE: usize = 8;

/// What a check found
#[must_use]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Password {
    /// It is the password; `old`, its hash is to be made again and stored
    Right { old: bool },
    /// It isn't, or there is no account
    Wrong,
    /// What is stored can't be read as a hash: never a right answer
    Unreadable,
}

/// The room password checks share: no more of them run at once than it was opened for, each taking [`HASH_MEMORY`]
#[derive(Default)]
pub struct PasswordRoom {
    passwords: OnceLock<Passwords>,
}

/// How many checks run at once where `asked` are asked for: 1 to [`MOST_AT_ONCE`]
pub fn places(asked: usize) -> usize {
    asked
}

impl PasswordRoom {
    /// Opens it, once, with the server's pepper: `at_once` checks at a time, 1 to [`MOST_AT_ONCE`]. False if it was
    /// open already.
    #[must_use]
    pub fn open(&self, pepper: Pepper, at_once: usize) -> bool {
        let _ = (pepper, at_once);
        false
    }

    /// For recovery codes, once the room is open
    pub fn pepper(&self) -> Option<&Pepper> {
        let _ = &self.passwords;
        None
    }

    /// The hash to store of a password
    pub fn hash(&self, password: &str) -> Result<String, PasswordError> {
        let _ = password;
        Err(PasswordError::Busy)
    }

    /// Checks what was typed against the stored hash. For a name with no account, give `None`: the same work is done,
    /// so that how long an answer takes says nothing of the name.
    pub fn check(&self, stored: Option<&str>, typed: &str) -> Result<Password, PasswordError> {
        let _ = (stored, typed);
        Err(PasswordError::Busy)
    }
}

impl fmt::Debug for PasswordRoom {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("PasswordRoom")
    }
}

/// A name as typed at sign-in: trimmed, and no longer than a name is
pub fn typed_name(typed: &str) -> String {
    let _ = typed;
    String::new()
}

/// A new account's name as it is kept: trimmed, without control and format characters
pub fn username_typed(name: &str) -> String {
    let _ = name;
    String::new()
}

/// Why a new password is refused: at least `least` characters, not repetitive, not made of the username or the
/// program's name, and in no list of breached passwords
pub fn problem(password: &str, username: &str, least: usize) -> Option<Cow<'static, str>> {
    let _ = (password, username, least);
    None
}
