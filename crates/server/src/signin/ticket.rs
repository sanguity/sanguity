//! What is held for a moment between two steps of a sign-in, in memory: a restart means entering the password again.
//! Times are in seconds since 1970.

use std::collections::HashMap;
use std::fmt;
use std::sync::{Mutex, MutexGuard, PoisonError};

use vault::error::VaultError;
use vault::password::{Secret, new_token, same, token_hash};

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

struct Ticket {
    first: First,
    until: i64,
    wrong: u8,
}

#[derive(Default)]
struct Held {
    /// By what `token_hash` makes of the ticket
    tickets: HashMap<String, Ticket>,
    /// By session: the digest of the one-time password its sign-in typed, and until when that counts
    typed: HashMap<i64, (String, i64)>,
}

/// The tickets given out, and the sessions whose sign-in typed a one-time password
#[derive(Default)]
pub struct Tickets {
    held: Mutex<Held>,
}

/// What stands for a stored password hash
pub fn digest(stored: &str) -> String {
    token_hash(stored)
}

/// Makes room for one more: what has ended goes, then a ticket of the account that holds the most, its oldest
fn make_room(tickets: &mut HashMap<String, Ticket>, now: i64) {
    tickets.retain(|_, ticket| ticket.until > now);
    if tickets.len() < MOST {
        return;
    }
    let mut held: HashMap<i64, usize> = HashMap::new();
    for ticket in tickets.values() {
        *held.entry(ticket.first.account).or_default() += 1;
    }
    let oldest = tickets
        .iter()
        .max_by_key(|(_, ticket)| {
            let account = held.get(&ticket.first.account).copied();
            (account, std::cmp::Reverse(ticket.until))
        })
        .map(|(hash, _)| hash.clone());
    if let Some(hash) = oldest {
        tickets.remove(&hash);
    }
}

impl Tickets {
    fn held(&self) -> MutexGuard<'_, Held> {
        // each change leaves what is held whole
        self.held.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// A new ticket for what the first step found
    pub fn issue(&self, first: First, now: i64) -> Result<Secret, VaultError> {
        let ticket = new_token()?;
        let mut held = self.held();
        if held.tickets.len() >= MOST {
            make_room(&mut held.tickets, now);
        }
        held.tickets.insert(
            token_hash(ticket.as_str()),
            Ticket {
                first,
                until: now.saturating_add(TTL),
                wrong: 0,
            },
        );
        Ok(ticket)
    }

    /// Whose ticket this is, while it is good
    pub fn get(&self, ticket: &str, now: i64) -> Option<i64> {
        let held = self.held();
        let found = held.tickets.get(&token_hash(ticket))?;
        (found.until > now).then_some(found.first.account)
    }

    /// Takes a good ticket, once
    pub fn consume(&self, ticket: &str, now: i64) -> Option<First> {
        let hash = token_hash(ticket);
        let mut held = self.held();
        if held.tickets.get(&hash)?.until <= now {
            return None;
        }
        held.tickets.remove(&hash).map(|ticket| ticket.first)
    }

    /// Counts a wrong answer; the [`TRIES`]th ends the ticket
    pub fn failed(&self, ticket: &str) {
        let hash = token_hash(ticket);
        let mut held = self.held();
        if let Some(found) = held.tickets.get_mut(&hash) {
            found.wrong = found.wrong.saturating_add(1);
            if found.wrong >= TRIES {
                held.tickets.remove(&hash);
            }
        }
    }

    /// Ends every ticket of an account: its sessions were ended
    pub fn invalidate(&self, account: i64) {
        self.held()
            .tickets
            .retain(|_, ticket| ticket.first.account != account);
    }

    /// Notes that `session`'s sign-in typed the account's one-time password, for `minutes`. Where there is no room it
    /// isn't noted, and the password is asked for.
    pub fn note_one_time(&self, session: i64, digest: String, now: i64, minutes: i64) {
        let mut held = self.held();
        if held.typed.len() >= MOST {
            held.typed.retain(|_, (_, until)| *until > now);
        }
        if held.typed.len() < MOST {
            let until = now.saturating_add(minutes.saturating_mul(60));
            held.typed.insert(session, (digest, until));
        }
    }

    /// Whether `session`'s sign-in typed the one-time password that is still the account's (`stored`), within the
    /// minutes
    pub fn typed_one_time(&self, session: i64, stored: &str, now: i64) -> bool {
        let digest = digest(stored);
        self.held()
            .typed
            .get(&session)
            .is_some_and(|(typed, until)| {
                *until > now && !stored.is_empty() && same(typed.as_bytes(), digest.as_bytes())
            })
    }
}

impl fmt::Debug for Tickets {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Tickets")
    }
}
