//! How often a sign-in may be tried, as `server/security.py`'s `Throttle` counts it. Kept in memory: a restart forgets
//! every count.
//!
//! A try has up to three keys: one account at one address, one address at any account, one account from any address.
//! Each has its free failures in [`WINDOW`]; after them each further try waits longer, doubling, up to [`MAX_WAIT`].
//! An account's own key also stops at [`HOURLY`] failures in any hour. An address is counted by its group
//! ([`address_group`]).
//!
//! The calendar feeds, the share links and the phones' uploads are counted by the same rules, with free tries of their
//! own and no hourly stop.
//!
//! The clock is the caller's: `now` is in seconds on a clock that never goes back, counted from any moment. A wall clock
//! can be set back; no wait is longer than its kind's longest either way.

use std::collections::HashMap;
use std::fmt;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};
use std::sync::{Mutex, MutexGuard, PoisonError};

use pycompat::text::{lower, strip};
use sha2::{Digest, Sha256};

use super::password::{typed_name, username_typed};

/// Seconds a failure counts towards the free tries
pub const WINDOW: f64 = 900.0;
/// The longest a wait grows to, in seconds
pub const MAX_WAIT: f64 = 900.0;
/// Seconds the failures of an account's own key are kept
pub const HOUR: f64 = 3600.0;
/// The most failures of an account's own key in any hour
pub const HOURLY: usize = 100;
/// The most keys kept of one step and kind: each step's counts have room of their own
pub const MAX_KEYS: usize = 10_000;
/// The most failures kept of one key
pub const MAX_TIMES: usize = 128;

/// What is tried
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
enum Step {
    SignIn,
    /// A browser that has signed in to the account before
    Known,
    Password,
    Code,
    Setup,
    Passkey,
    PasskeyOptions,
    Provider,
    Feed,
    Link,
    Upload,
    UploadSecret,
}

impl Step {
    fn name(self) -> &'static str {
        match self {
            Self::SignIn => "in",
            Self::Known => "dev",
            Self::Password => "pw",
            Self::Code => "2fa",
            Self::Setup => "setup",
            Self::Passkey => "passkey",
            Self::PasskeyOptions => "passkey-options",
            Self::Provider => "oidc",
            Self::Feed => "feed",
            Self::Link => "link",
            Self::Upload => "upload",
            Self::UploadSecret => "upload-secret",
        }
    }
}

/// Whose failures a key counts
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
enum Kind {
    /// One account, or one browser, at one address
    Pair,
    /// One address
    Ip,
    /// One account, from anywhere
    User,
    /// Tokens that open nothing, from one address
    Wrong,
    /// One calendar feed
    Feed,
    /// One share link's views
    Link,
    /// One share link's pictures
    Photo,
}

/// What tries are counted under. Made by this module's functions alone, and shows neither name nor address.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct Key {
    step: Step,
    kind: Kind,
    /// SHA-256 of the parts, so that a key is of one size whatever was typed
    id: [u8; 32],
}

impl fmt::Debug for Key {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Key({:?}, {:?})", self.kind, self.step)
    }
}

/// Every key is built here: each part has its `%` and `|` escaped, so no typed text spells another part
fn key(kind: Kind, step: Step, parts: &[&str]) -> Key {
    let mut hash = Sha256::new();
    hash.update(step.name());
    for part in parts {
        hash.update("|");
        hash.update(part.replace('%', "%25").replace('|', "%7C"));
    }
    Key {
        step,
        kind,
        id: hash.finalize().into(),
    }
}

/// Where tries are counted from: an IPv4 address, or an IPv6 address's /64. An IPv6 address that carries an IPv4
/// address (mapped, translated, 6to4, Teredo) counts as that address, and a link-local one as itself.
pub fn address_group(address: IpAddr) -> String {
    let six = match address {
        IpAddr::V4(four) => return four.to_string(),
        IpAddr::V6(six) => six,
    };
    if let Some(four) = carried(six) {
        return four.to_string();
    }
    // every link's addresses are in the one /64
    if six.is_unicast_link_local() {
        return six.to_string();
    }
    let network = Ipv6Addr::from_bits(six.to_bits() >> 64 << 64);
    format!("{network}/64")
}

fn carried(six: Ipv6Addr) -> Option<Ipv4Addr> {
    if let Some(four) = six.to_ipv4_mapped() {
        return Some(four);
    }
    match six.segments() {
        [0x2002, high, low, ..] => {
            Some(Ipv4Addr::from_bits(u32::from(high) << 16 | u32::from(low)))
        }
        // Teredo's client address is the last 32 bits, turned over
        [0x2001, 0, .., high, low] => Some(Ipv4Addr::from_bits(
            !(u32::from(high) << 16 | u32::from(low)),
        )),
        // translated from IPv4 (64:ff9b::/96 and 64:ff9b:1::/48)
        [0x64, 0xff9b, 0, 0, 0, 0, high, low] | [0x64, 0xff9b, 1, .., high, low] => {
            Some(Ipv4Addr::from_bits(u32::from(high) << 16 | u32::from(low)))
        }
        _ => None,
    }
}

/// An account's name as its keys hold it: every spelling of it one
fn folded(name: &str) -> String {
    lower(strip(name))
}

/// A browser that has signed in to the account before
#[derive(Clone, Copy)]
pub struct Known<'a> {
    /// The account's name as it is stored
    pub username: &'a str,
    /// What is stored of the browser's cookie
    pub device: &'a str,
}

/// A sign-in with a password. `typed` is the name as it was typed, and is counted the same whether or not there is such
/// an account. A browser known to the account counts on its own. The first key is the one a right password clears.
pub fn login(typed: &str, address: IpAddr, known: Option<Known<'_>>) -> Vec<Key> {
    if let Some(Known { username, device }) = known {
        return vec![key(Kind::Pair, Step::Known, &[device, &folded(username)])];
    }
    let name = folded(&username_typed(&typed_name(typed)));
    let group = address_group(address);
    vec![
        key(Kind::Pair, Step::SignIn, &[&name, &group]),
        key(Kind::Ip, Step::SignIn, &[&group]),
        key(Kind::User, Step::SignIn, &[&name]),
    ]
}

/// The password asked of a signed-in session
pub fn password(username: &str, address: IpAddr) -> Vec<Key> {
    let name = folded(username);
    vec![
        key(
            Kind::Pair,
            Step::Password,
            &[&name, &address_group(address)],
        ),
        key(Kind::User, Step::Password, &[&name]),
    ]
}

/// A code from the authenticator app, or a recovery code; `from_anywhere`, counted on the account too (the second step
/// of signing in and the fresh check, not turning codes on or making new recovery codes)
pub fn code(account: i64, address: IpAddr, from_anywhere: bool) -> Vec<Key> {
    let account = account.to_string();
    let group = address_group(address);
    let mut keys = vec![key(Kind::Pair, Step::Code, &[&account, &group])];
    if from_anywhere {
        keys.push(key(Kind::User, Step::Code, &[&account]));
    }
    keys
}

/// The code of first-time setup
pub fn setup(address: IpAddr) -> Vec<Key> {
    vec![key(Kind::Pair, Step::Setup, &[&address_group(address)])]
}

/// A passkey's answer: `account` for a signed-in session's fresh check, `device` for a browser that has signed in here
pub fn passkey(address: IpAddr, device: Option<&str>, account: Option<i64>) -> Vec<Key> {
    let step = Step::Passkey;
    let group = address_group(address);
    vec![match (account, device) {
        (Some(account), _) => key(Kind::Pair, step, &[&account.to_string(), &group]),
        (None, Some(device)) => key(Kind::Pair, step, &[device]),
        (None, None) => key(Kind::Ip, step, &[&group]),
    }]
}

/// Asking for a passkey's challenge: `account` after a first step, `device` for a browser that has signed in here
pub fn passkey_options(address: IpAddr, device: Option<&str>, account: Option<i64>) -> Vec<Key> {
    let step = Step::PasskeyOptions;
    let group = address_group(address);
    vec![match (account, device) {
        (Some(account), _) => key(Kind::Ip, step, &["u", &account.to_string(), &group]),
        (None, Some(device)) => key(Kind::Ip, step, &["d", device]),
        (None, None) => key(Kind::Ip, step, &[&group]),
    }]
}

/// A return from the sign-in provider
pub fn provider(address: IpAddr, device: Option<&str>) -> Vec<Key> {
    vec![match device {
        Some(device) => key(Kind::Pair, Step::Provider, &[device]),
        None => key(Kind::Ip, Step::Provider, &[&address_group(address)]),
    }]
}

/// A calendar feed asked for with a token that opens none, by address
pub fn feed_wrong(address: IpAddr) -> Vec<Key> {
    vec![key(Kind::Wrong, Step::Feed, &[&address_group(address)])]
}

/// Every fetch of a calendar feed, by what is stored of its token
pub fn feed(token: &str) -> Vec<Key> {
    vec![key(Kind::Feed, Step::Feed, &[token])]
}

/// A share link asked for with a token that opens none, by address
pub fn link_wrong(address: IpAddr) -> Vec<Key> {
    vec![key(Kind::Wrong, Step::Link, &[&address_group(address)])]
}

/// Every view of a share link, by what is stored of its token
pub fn link(token: &str) -> Vec<Key> {
    vec![key(Kind::Link, Step::Link, &[token])]
}

/// Every picture a share link's page shows, counted apart from its views
pub fn photo(token: &str) -> Vec<Key> {
    vec![key(Kind::Photo, Step::Link, &[token])]
}

/// A phone's upload whose signature no secret made, by address
pub fn upload_signature(address: IpAddr) -> Vec<Key> {
    vec![key(Kind::Wrong, Step::Upload, &[&address_group(address)])]
}

/// A phone's upload with a secret that is none, by address, counted apart from the signed ones
pub fn upload_secret(address: IpAddr) -> Vec<Key> {
    vec![key(
        Kind::Wrong,
        Step::UploadSecret,
        &[&address_group(address)],
    )]
}

/// The free failures the settings allow of each kind, where they are lower than the built-in ones
#[derive(Debug, Clone, Copy, Default)]
pub struct Tries {
    pub here: Option<usize>,
    pub address: Option<usize>,
    pub account: Option<usize>,
}

impl Tries {
    /// The free failures of a kind; a setting never raises them, and 0 is none. The settings are the sign-in's alone.
    fn free(self, kind: Kind) -> usize {
        let (built_in, set) = match kind {
            Kind::Pair => (5, self.here),
            Kind::Ip => (20, self.address),
            Kind::User => (30, self.account),
            Kind::Wrong => (10, None),
            Kind::Feed => (30, None),
            Kind::Link | Kind::Photo => (60, None),
        };
        set.filter(|&set| set > 0)
            .map_or(built_in, |set| set.min(built_in))
    }
}

fn kept_for(kind: Kind) -> f64 {
    match kind {
        Kind::User => HOUR,
        Kind::Pair | Kind::Ip | Kind::Wrong | Kind::Feed | Kind::Link | Kind::Photo => WINDOW,
    }
}

/// The failures of the keys of one step and kind, each key's oldest first
type Counts = HashMap<[u8; 32], Vec<f64>>;

#[derive(Default)]
struct Counted {
    tries: Tries,
    counts: HashMap<(Step, Kind), Counts>,
}

impl Counted {
    /// Seconds until this key may be tried; what is too old to matter is dropped
    fn key_wait(&mut self, key: Key, now: f64) -> u64 {
        let free = self.tries.free(key.kind);
        let Some(counts) = self.counts.get_mut(&(key.step, key.kind)) else {
            return 0;
        };
        let Some(times) = counts.get_mut(&key.id) else {
            return 0;
        };
        times.retain(|at| now - at < kept_for(key.kind));
        if times.is_empty() {
            counts.remove(&key.id);
            return 0;
        }
        let mut wait = 0.0_f64;
        // until the oldest of the last hour's hundred ages out of it
        if key.kind == Kind::User
            && let Some(at) = times.iter().rev().nth(HOURLY - 1)
        {
            wait = (at + HOUR - now).ceil().min(HOUR);
        }
        let recent = times.iter().filter(|at| now - **at < WINDOW).count();
        if recent >= free
            && let Some(last) = times.iter().rev().find(|at| now - **at < WINDOW)
        {
            let doublings = i32::try_from(recent - free).map_or(10, |over| over.min(10));
            let until =
                last + (f64::from(2_u32.pow(doublings.unsigned_abs())) * 30.0).min(MAX_WAIT);
            wait = wait.max((until - now).trunc().min(MAX_WAIT));
        }
        // whole seconds, none below 0
        wait as u64
    }

    fn wait(&mut self, keys: &[Key], now: f64) -> u64 {
        keys.iter()
            .map(|&key| self.key_wait(key, now))
            .max()
            .unwrap_or(0)
    }

    fn add(&mut self, keys: &[Key], now: f64, most: usize) {
        for key in keys {
            let counts = self.counts.entry((key.step, key.kind)).or_default();
            let times = counts.entry(key.id).or_default();
            times.push(now);
            if times.len() > MAX_TIMES {
                times.remove(0);
            }
            if counts.len() > most {
                make_room(counts, &key.id, now, kept_for(key.kind), most);
            }
        }
    }
}

/// Forgets what has aged out; where that isn't enough, a tenth at once (so this runs once for that many new keys):
/// the keys with the fewest failures, idlest first, so that those that hold someone back go last. Never the key just
/// counted: one that is new is counted although every other has more.
fn make_room(counts: &mut Counts, added: &[u8; 32], now: f64, kept: f64, most: usize) {
    counts.retain(|_, times| times.last().is_some_and(|last| now - last < kept));
    if counts.len() <= most {
        return;
    }
    let drop = counts.len() - most * 9 / 10;
    let mut ranked: Vec<(usize, f64, [u8; 32])> = counts
        .iter()
        .filter(|(id, _)| *id != added)
        .map(|(id, times)| {
            let last = times.last().copied().unwrap_or_default();
            (times.len(), last, *id)
        })
        .collect();
    ranked.sort_unstable_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));
    for (_, _, id) in ranked.into_iter().take(drop) {
        counts.remove(&id);
    }
}

/// The tries counted
pub struct Throttle {
    counted: Mutex<Counted>,
    most: usize,
}

impl Default for Throttle {
    fn default() -> Self {
        Self::holding(MAX_KEYS)
    }
}

impl Throttle {
    /// One that keeps at most `most` keys of each step and kind
    pub fn holding(most: usize) -> Self {
        Self {
            counted: Mutex::default(),
            most,
        }
    }

    fn counted(&self) -> MutexGuard<'_, Counted> {
        // nothing here can stop half way through a change
        self.counted.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Takes the free tries the settings allow
    pub fn lower(&self, tries: Tries) {
        self.counted().tries = tries;
    }

    /// Seconds before another try (0: now)
    pub fn wait(&self, keys: &[Key], now: f64) -> u64 {
        self.counted().wait(keys, now)
    }

    /// A try about to be checked, counted before it is, so that tries sent together don't all pass: the seconds to
    /// wait, with nothing counted; or 0, with the try counted as a failure until [`Throttle::give_back`]
    #[must_use = "a number above 0 says the try may not be checked"]
    pub fn take(&self, keys: &[Key], now: f64) -> u64 {
        let mut counted = self.counted();
        let wait = counted.wait(keys, now);
        if wait == 0 {
            counted.add(keys, now, self.most);
        }
        wait
    }

    /// Takes back the count of a try that was right, or never checked
    pub fn give_back(&self, keys: &[Key]) {
        let mut counted = self.counted();
        for key in keys {
            if let Some(counts) = counted.counts.get_mut(&(key.step, key.kind))
                && let Some(times) = counts.get_mut(&key.id)
            {
                times.pop();
                if times.is_empty() {
                    counts.remove(&key.id);
                }
            }
        }
    }

    /// Counts a failure
    pub fn fail(&self, keys: &[Key], now: f64) {
        self.counted().add(keys, now, self.most);
    }

    /// Forgets the keys' failures
    pub fn clear(&self, keys: &[Key]) {
        let mut counted = self.counted();
        for key in keys {
            if let Some(counts) = counted.counts.get_mut(&(key.step, key.kind)) {
                counts.remove(&key.id);
            }
        }
    }

    /// How many keys are kept
    pub fn len(&self) -> usize {
        self.counted().counts.values().map(HashMap::len).sum()
    }

    /// Whether no key is kept
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

impl fmt::Debug for Throttle {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Throttle")
    }
}
