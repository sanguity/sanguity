//! A create sent twice is made once. A create answered 201 is remembered by who sent it, its path and its
//! `X-Sanguity-Once` key; the same again gets the same answer while its sender may still do what let the first in.
//! In memory, and bounded for each account and in all

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use bytes::Bytes;
use http::{HeaderMap, HeaderValue};
use sha2::{Digest, Sha256};
use store::rows::login::TokenHash;
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};

use crate::http::reply::{Reply, Sent};
use crate::http::req::{M, Req};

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
pub struct LetIn(Arc<Mutex<Standing>>);

#[derive(Default)]
struct Standing {
    let_in: Let,
    /// The route asked a role itself
    asked: bool,
    /// The route has ended its own access: nothing more is asked of it
    forgotten: bool,
}

impl LetIn {
    pub fn new(let_in: Let) -> LetIn {
        LetIn(Arc::new(Mutex::new(Standing {
            let_in,
            ..Standing::default()
        })))
    }

    fn standing(&self) -> MutexGuard<'_, Standing> {
        // each change is one assignment or one push
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Adds a role the route asked for itself
    pub fn role(&self, profile: ProfileId, need: Role) {
        let mut standing = self.standing();
        standing.asked = true;
        standing.forgotten = false;
        standing.let_in.roles.push((profile, need));
    }

    /// Adds that only an admin may do what the route does
    pub fn admin(&self) {
        let mut standing = self.standing();
        standing.forgotten = false;
        standing.let_in.admin = true;
    }

    /// For a route whose own write has just ended what let it in (leaving a profile, removing it, removing or demoting
    /// oneself): what it writes after is not asked again
    pub fn forget(&self) {
        let mut standing = self.standing();
        standing.forgotten = true;
        standing.let_in.admin = false;
        standing.let_in.roles.clear();
    }

    /// What let the request in, now
    pub fn now(&self) -> Let {
        self.standing().let_in.clone()
    }

    /// What is to be asked again; None where the route has ended its own access
    pub fn asks(&self) -> Option<Let> {
        let standing = self.standing();
        (!standing.forgotten).then(|| standing.let_in.clone())
    }

    /// Whether the route asked a role itself
    pub fn asked_a_role(&self) -> bool {
        self.standing().asked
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
    pub fn of(req: &Req, user: UserId, sign_in: &TokenHash) -> Option<Key> {
        let sent = req.headers.get(HEADER)?.as_bytes();
        if req.method != M::Post || sent.is_empty() || sent.len() > 100 {
            return None;
        }
        let mut hash = Sha256::new();
        for part in [sign_in.expose().as_bytes(), req.path.as_bytes(), sent] {
            hash.update((part.len() as u64).to_le_bytes());
            hash.update(part);
        }
        Some(Key {
            user: user.0,
            of: hash.finalize().into(),
        })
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

#[derive(Clone)]
struct Kept {
    /// Its place among the answers, oldest first
    at: u64,
    until: i64,
    headers: HeaderMap,
    body: Bytes,
    let_in: Let,
}

impl Kept {
    fn size(&self) -> usize {
        let headers = self.headers.iter();
        self.body.len()
            + headers
                .map(|(name, value)| name.as_str().len() + value.len())
                .sum::<usize>()
    }
}

#[derive(Default)]
struct State {
    kept: HashMap<Key, Kept>,
    oldest: BTreeMap<u64, Key>,
    next: u64,
    bytes: usize,
    running: HashSet<Key>,
    /// The account of each repeat that waits
    waiting: Vec<i64>,
}

impl State {
    fn forget(&mut self, key: &Key) {
        if let Some(kept) = self.kept.remove(key) {
            self.oldest.remove(&kept.at);
            self.bytes -= kept.size();
        }
    }

    /// How many answers of this account are kept, and their bytes
    fn held_by(&self, user: i64) -> (usize, usize) {
        let own = self.kept.iter().filter(|(key, _)| key.user == user);
        own.fold((0, 0), |(count, bytes), (_, kept)| {
            (count + 1, bytes + kept.size())
        })
    }
}

/// The creates answered lately, by their keys
#[derive(Default)]
pub struct Once {
    limits: Limits,
    state: Mutex<State>,
    answered: Condvar,
}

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
pub struct Ticket<'a> {
    once: &'a Once,
    key: Key,
    waited: bool,
}

impl Once {
    /// With other limits than the server's
    pub fn with(limits: Limits) -> Once {
        Once {
            limits,
            ..Once::default()
        }
    }

    fn state(&self) -> MutexGuard<'_, State> {
        // every change leaves the counts matching the entries, so a panic leaves nothing half set
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// How many repeats wait now
    pub fn waiting(&self) -> usize {
        self.state().waiting.len()
    }

    /// How many answers are kept, and their bytes
    pub fn held(&self) -> (usize, usize) {
        let state = self.state();
        (state.kept.len(), state.bytes)
    }

    /// A create under `key` at `now`, in seconds: it waits while another under the key is being answered
    pub fn begin(&self, key: Key, now: i64, still: &dyn StillIn) -> Begin<'_> {
        let until = Instant::now() + self.limits.wait;
        let mut state = self.state();
        let mut waited = false;
        let found = loop {
            if state.kept.get(&key).is_some_and(|kept| kept.until < now) {
                state.forget(&key);
            }
            if let Some(kept) = state.kept.get(&key) {
                break Found::Kept(kept.clone());
            }
            if state.running.insert(key) {
                break Found::Mine;
            }
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break Found::Unanswered;
            }
            // a place is taken once, and held until the wait is over
            if !waited {
                let own = state.waiting.iter().filter(|&&user| user == key.user);
                if state.waiting.len() >= self.limits.waiting
                    || own.count() >= self.limits.waiting_of_one
                {
                    return Begin::Busy;
                }
                state.waiting.push(key.user);
                waited = true;
            }
            state = match self.answered.wait_timeout(state, left) {
                Ok((state, _)) => state,
                Err(poisoned) => poisoned.into_inner().0,
            };
        };
        if waited && let Some(at) = state.waiting.iter().position(|&user| user == key.user) {
            state.waiting.swap_remove(at);
        }
        // the database is asked with nothing held here
        drop(state);
        match found {
            Found::Mine => Begin::Run(Ticket {
                once: self,
                key,
                waited,
            }),
            Found::Kept(kept) if still.still(&kept.let_in) => Begin::Repeat(repeat(kept)),
            Found::Kept(_) | Found::Unanswered => Begin::AsSent,
        }
    }
}

/// What a wait under a key ends with
enum Found {
    Mine,
    Kept(Kept),
    Unanswered,
}

impl Ticket<'_> {
    /// Whether it waited for another create under the key before it was given this one
    pub fn waited(&self) -> bool {
        self.waited
    }

    /// Remembers the answer, where it is a 201 small enough to keep
    pub fn keep(self, reply: &Reply, let_in: Let, now: i64) {
        let body = match &reply.out {
            Sent::Bytes(body) => body.clone(),
            Sent::Nothing => Bytes::new(),
            Sent::Reader(..) | Sent::Writes(_) => return,
        };
        let limits = self.once.limits;
        if reply.status != 201 || body.len() > limits.biggest {
            return;
        }
        let mut state = self.once.state();
        let kept = Kept {
            at: state.next,
            until: now.saturating_add(limits.keep),
            headers: reply.headers.clone(),
            body,
            let_in,
        };
        let size = kept.size();
        if size > limits.bytes_of_one.min(limits.bytes) {
            return;
        }
        state.next += 1;
        let ended: Vec<Key> = state
            .kept
            .iter()
            .filter(|(_, kept)| kept.until < now)
            .map(|(key, _)| *key)
            .collect();
        for key in &ended {
            state.forget(key);
        }
        // an account's own oldest make room for its next, before anyone else's
        loop {
            let (count, bytes) = state.held_by(self.key.user);
            if count < limits.most_of_one && bytes + size <= limits.bytes_of_one {
                break;
            }
            let mut own = state.oldest.values().filter(|k| k.user == self.key.user);
            let Some(oldest) = own.next().copied() else {
                break;
            };
            state.forget(&oldest);
        }
        while state.kept.len() >= limits.most || state.bytes + size > limits.bytes {
            let Some(oldest) = state.oldest.values().next().copied() else {
                break;
            };
            state.forget(&oldest);
        }
        state.bytes += size;
        state.oldest.insert(kept.at, self.key);
        state.kept.insert(self.key, kept);
    }
}

impl Drop for Ticket<'_> {
    fn drop(&mut self) {
        self.once.state().running.remove(&self.key);
        self.once.answered.notify_all();
    }
}

fn repeat(kept: Kept) -> Reply {
    let mut headers = kept.headers;
    headers.insert("x-sanguity-repeat", HeaderValue::from_static("1"));
    Reply {
        status: 201,
        headers,
        out: Sent::Bytes(kept.body),
    }
}
