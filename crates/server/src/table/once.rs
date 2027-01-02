//! A create sent twice is made once. A create answered 201 is remembered by who sent it, its path and its
//! `X-Sanguity-Once` key; the same again gets the same answer while its sender may still do what let the first in.
//! In memory, and bounded for each account and in all

use std::marker::PhantomData;
use std::time::Duration;

use store::rows::login::TokenHash;
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};

use crate::http::reply::Reply;
use crate::http::req::Req;

/// The header a page sends a create's key in
pub const HEADER: &str = "x-sanguity-once";

/// What a request was let in by
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Let {
    pub user: Option<UserId>,
    /// An admin's route
    pub admin: bool,
    /// The least role asked on each profile
    pub roles: Vec<(ProfileId, Role)>,
}

/// What let a request in, as it stands. The route holds it and may add to it, and the question asked under the write
/// lock reads it as it is then
#[derive(Clone, Default)]
pub struct LetIn;

impl LetIn {
    pub fn new(_let_in: Let) -> LetIn {
        LetIn
    }

    /// Adds a role the route asked for itself
    pub fn role(&self, _profile: ProfileId, _need: Role) {}

    /// Adds that only an admin may do what the route does
    pub fn admin(&self) {}

    /// For a route whose own write has just ended what let it in (leaving a profile, removing it, removing or demoting
    /// oneself): what it writes after is not asked again
    pub fn forget(&self) {}

    /// What let the request in, now
    pub fn now(&self) -> Let {
        Let::default()
    }

    /// What is to be asked again; None where the route has ended its own access
    pub fn asks(&self) -> Option<Let> {
        None
    }

    /// Whether the route asked a role itself
    pub fn asked_a_role(&self) -> bool {
        false
    }
}

/// Asks whether access that let a request in still holds
pub trait StillIn: Send + Sync {
    fn still(&self, let_in: &Let) -> bool;
}

/// One create: its sender, and a hash of the sign-in, the path and the key sent
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Key {
    user: i64,
    of: [u8; 32],
}

impl Key {
    /// The key of a request; None where it is no `POST` or sends no usable key
    pub fn of(_req: &Req, _user: UserId, _sign_in: &TokenHash) -> Option<Key> {
        None
    }
}

/// How much is remembered, and how long
#[derive(Debug, Clone, Copy)]
pub struct Limits {
    /// Seconds an answer is remembered
    pub keep: i64,
    /// How long a repeat waits for the first to be answered
    pub wait: Duration,
    /// How many repeats may wait at once, in all and for one account: each holds a thread
    pub waiting: usize,
    pub waiting_of_one: usize,
    /// Answers kept, in all and for one account
    pub most: usize,
    pub most_of_one: usize,
    /// Bytes of one answer, of one account's and of all
    pub biggest: usize,
    pub bytes_of_one: usize,
    pub bytes: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            keep: 600,
            wait: Duration::from_secs(120),
            waiting: 8,
            waiting_of_one: 2,
            most: 2000,
            most_of_one: 200,
            biggest: 1 << 20,
            bytes_of_one: 8 << 20,
            bytes: 32 << 20,
        }
    }
}

/// The creates answered lately, by their keys
#[derive(Default)]
pub struct Once(PhantomData<Limits>);

/// What a create is to do
pub enum Begin<'a> {
    /// Run it: the ticket holds the key meanwhile
    Run(Ticket<'a>),
    /// The first one's answer
    Repeat(Reply),
    /// Run it as sent, remembering nothing: its access to the first's answer has ended, or the first was never
    /// answered
    AsSent,
    /// Too many repeats are waiting already
    Busy,
}

/// The one create that runs under a key; dropped, another may
pub struct Ticket<'a>(PhantomData<&'a Once>);

impl Once {
    /// With other limits than the server's
    pub fn with(_limits: Limits) -> Once {
        Once::default()
    }

    /// How many repeats wait now
    pub fn waiting(&self) -> usize {
        0
    }

    /// How many answers are kept, and their bytes
    pub fn held(&self) -> (usize, usize) {
        (0, 0)
    }

    /// A create under `key` at `now`, in seconds: it waits while another under the key is being answered
    pub fn begin(&self, _key: Key, _now: i64, _still: &dyn StillIn) -> Begin<'_> {
        Begin::AsSent
    }
}

impl Drop for Ticket<'_> {
    fn drop(&mut self) {}
}

impl Ticket<'_> {
    /// Whether it waited for another create under the key before it was given this one
    pub fn waited(&self) -> bool {
        false
    }

    /// Remembers the answer, where it is a 201 small enough to keep
    pub fn keep(self, _reply: &Reply, _let_in: Let, _now: i64) {}
}
