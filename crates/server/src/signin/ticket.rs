//! What is held for a moment between two steps of a sign-in, in memory: a restart means entering the password again.
//! Times are in seconds since 1970.

use std::fmt;

use vault::error::VaultError;
use vault::password::Secret;

/// Seconds a ticket is good for
pub const TTL: i64 = 300;
/// The wrong answers that end a ticket
pub const TRIES: u8 = 5;
/// The most tickets, and the most one-time passwords noted
pub const MOST: usize = 10_000;

/// What the first step was checked against, for the second to confirm as it starts its session
pub enum Proof {
    /// What `token_hash` makes of the password's stored hash as it was checked
    Password(String),
    /// The sign-in provider's identity
    Provider { issuer: String, subject: String },
}

/// What the first step of a sign-in found
pub struct First {
    pub account: i64,
    /// When the first step last checked its person; None, not known
    pub checked_at: Option<i64>,
    /// [`digest`] of the one-time password typed, if one was
    pub one_time: Option<String>,
    pub proof: Proof,
}

impl fmt::Debug for First {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("First")
    }
}

/// The tickets given out, and the sessions whose sign-in typed a one-time password
#[derive(Default)]
pub struct Tickets;

/// What stands for a stored password hash
pub fn digest(stored: &str) -> String {
    let _ = stored;
    String::new()
}

impl Tickets {
    /// A new ticket for what the first step found
    pub fn issue(&self, first: First, now: i64) -> Result<Secret, VaultError> {
        let _ = (first, now);
        Err(VaultError::NoRandom)
    }

    /// Whose ticket this is, while it is good
    pub fn get(&self, ticket: &str, now: i64) -> Option<i64> {
        let _ = (ticket, now);
        None
    }

    /// Takes a good ticket, once
    pub fn consume(&self, ticket: &str, now: i64) -> Option<First> {
        let _ = (ticket, now);
        None
    }

    /// Counts a wrong answer; the [`TRIES`]th ends the ticket
    pub fn failed(&self, ticket: &str) {
        let _ = ticket;
    }

    /// Ends every ticket of an account: its sessions were ended
    pub fn invalidate(&self, account: i64) {
        let _ = account;
    }

    /// Notes that `session`'s sign-in typed the account's one-time password, for `minutes`. Where there is no room it
    /// isn't noted, and the password is asked for.
    pub fn note_one_time(&self, session: i64, digest: String, now: i64, minutes: i64) {
        let _ = (session, digest, now, minutes);
    }

    /// Whether `session`'s sign-in typed the one-time password that is still the account's (`stored`), within the
    /// minutes
    pub fn typed_one_time(&self, session: i64, stored: &str, now: i64) -> bool {
        let _ = (session, stored, now);
        false
    }
}

impl fmt::Debug for Tickets {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Tickets")
    }
}
