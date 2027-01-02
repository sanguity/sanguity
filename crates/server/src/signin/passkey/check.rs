//! What is checked of a passkey made or used: the browser's answer as py_webauthn reads it, in its order and with its
//! words. Stricter where 0.4.2 let something odd through: see each refusal without words of its own.

use std::fmt;

use pycompat::json::Value;
use store::rows::UserId;

use super::{Challenge, Problem};

/// A passkey just made
pub struct New {
    pub id: Vec<u8>,
    /// The public key as the authenticator wrote it
    pub cose: Vec<u8>,
    pub count: u32,
    /// Whether it checked who holds it
    pub verified: bool,
    /// How the browser says it is reached
    pub transports: Vec<&'static str>,
}

impl New {
    /// The id as it is stored
    pub fn credential(&self) -> String {
        String::new()
    }
}

/// Its type alone
impl fmt::Debug for New {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("New")
    }
}

/// A stored passkey, as a use of it is checked against
#[derive(Clone, Copy)]
pub struct Key<'a> {
    pub cose: &'a [u8],
    pub count: i64,
    /// The account it belongs to
    pub user: UserId,
    /// That account's handle, if it has one
    pub handle: Option<&'a str>,
}

/// A passkey's use that passed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Used {
    /// The count the passkey gave now
    pub count: i64,
    /// The stored count it was checked against
    pub seen: i64,
    /// Whether it checked who holds it
    pub verified: bool,
}

/// Whether a browser's answer to [`super::options_to_make`] is a new passkey for the challenge it was asked with
pub fn made(credential: &Value, challenge: &Challenge) -> Result<New, Problem> {
    let _ = (credential, challenge);
    Err(Problem::none())
}

/// The id a browser's answer names, by which the passkey is looked up
pub fn asked_id(credential: &Value) -> Result<&str, Problem> {
    let _ = credential;
    Err(Problem::none())
}

/// Whether a browser's answer to [`super::options_to_use`] is this stored passkey's, for the challenge it was asked
/// with. The count it gives and the one it was checked against are for the store to hold to each other as it writes
pub fn used(credential: &Value, challenge: &Challenge, key: &Key<'_>) -> Result<Used, Problem> {
    let _ = (credential, challenge, key);
    Err(Problem::none())
}
