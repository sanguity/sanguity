//! How often a sign-in may be tried, as `server/security.py`'s `Throttle` counts it. Kept in memory: a restart forgets
//! every count.
//!
//! A try has up to three keys: one account at one address, one address at any account, one account from any address.
//! Each has its free failures in [`WINDOW`]; after them each further try waits longer, doubling, up to [`MAX_WAIT`].
//! An account's own key also stops at [`HOURLY`] failures in any hour. An address is counted by its group
//! ([`address_group`]).
//!
//! The calendar feeds and the share links are counted by the same rules, with free tries of their own and no hourly
//! stop.
//!
//! The clock is the caller's: `now` is in seconds on a clock that never goes back, counted from any moment. A wall clock
//! can be set back; no wait is longer than its kind's longest either way.

use std::fmt;
use std::net::IpAddr;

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

/// What tries are counted under. Made by this module's functions alone, and shows neither name nor address.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct Key;

impl fmt::Debug for Key {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Key")
    }
}

/// Where tries are counted from: an IPv4 address, or an IPv6 address's /64. An IPv6 address that carries an IPv4
/// address (mapped, translated, 6to4, Teredo) counts as that address, and a link-local one as itself.
pub fn address_group(address: IpAddr) -> String {
    let _ = address;
    String::new()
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
    let _ = (typed, address, known);
    Vec::new()
}

/// The password asked of a signed-in session
pub fn password(username: &str, address: IpAddr) -> Vec<Key> {
    let _ = (username, address);
    Vec::new()
}

/// A code from the authenticator app, or a recovery code; `from_anywhere`, counted on the account too (the second step
/// of signing in and the fresh check, not turning codes on or making new recovery codes)
pub fn code(account: i64, address: IpAddr, from_anywhere: bool) -> Vec<Key> {
    let _ = (account, address, from_anywhere);
    Vec::new()
}

/// The code of first-time setup
pub fn setup(address: IpAddr) -> Vec<Key> {
    let _ = address;
    Vec::new()
}

/// A passkey's answer: `account` for a signed-in session's fresh check, `device` for a browser that has signed in here
pub fn passkey(address: IpAddr, device: Option<&str>, account: Option<i64>) -> Vec<Key> {
    let _ = (address, device, account);
    Vec::new()
}

/// Asking for a passkey's challenge: `account` after a first step, `device` for a browser that has signed in here
pub fn passkey_options(address: IpAddr, device: Option<&str>, account: Option<i64>) -> Vec<Key> {
    let _ = (address, device, account);
    Vec::new()
}

/// A return from the sign-in provider
pub fn provider(address: IpAddr, device: Option<&str>) -> Vec<Key> {
    let _ = (address, device);
    Vec::new()
}

/// A calendar feed asked for with a token that opens none, by address
pub fn feed_wrong(address: IpAddr) -> Vec<Key> {
    let _ = address;
    Vec::new()
}

/// Every fetch of a calendar feed, by what is stored of its token
pub fn feed(token: &str) -> Vec<Key> {
    let _ = token;
    Vec::new()
}

/// A share link asked for with a token that opens none, by address
pub fn link_wrong(address: IpAddr) -> Vec<Key> {
    let _ = address;
    Vec::new()
}

/// Every view of a share link, by what is stored of its token
pub fn link(token: &str) -> Vec<Key> {
    let _ = token;
    Vec::new()
}

/// Every picture a share link's page shows, counted apart from its views
pub fn photo(token: &str) -> Vec<Key> {
    let _ = token;
    Vec::new()
}

/// The free failures the settings allow of each kind, where they are lower than the built-in ones
#[derive(Debug, Clone, Copy, Default)]
pub struct Tries {
    pub here: Option<usize>,
    pub address: Option<usize>,
    pub account: Option<usize>,
}

/// The tries counted
pub struct Throttle;

impl Default for Throttle {
    fn default() -> Self {
        Self::holding(MAX_KEYS)
    }
}

impl Throttle {
    /// One that keeps at most `most` keys of each step and kind
    pub fn holding(most: usize) -> Self {
        let _ = most;
        Self
    }

    /// Takes the free tries the settings allow
    pub fn lower(&self, tries: Tries) {
        let _ = tries;
    }

    /// Seconds before another try (0: now)
    pub fn wait(&self, keys: &[Key], now: f64) -> u64 {
        let _ = (keys, now);
        0
    }

    /// A try about to be checked, counted before it is, so that tries sent together don't all pass: the seconds to
    /// wait, with nothing counted; or 0, with the try counted as a failure until [`Throttle::give_back`]
    #[must_use = "a number above 0 says the try may not be checked"]
    pub fn take(&self, keys: &[Key], now: f64) -> u64 {
        let _ = (keys, now);
        0
    }

    /// Takes back the count of a try that was right, or never checked
    pub fn give_back(&self, keys: &[Key]) {
        let _ = keys;
    }

    /// Counts a failure
    pub fn fail(&self, keys: &[Key], now: f64) {
        let _ = (keys, now);
    }

    /// Forgets the keys' failures
    pub fn clear(&self, keys: &[Key]) {
        let _ = keys;
    }

    /// How many keys are kept
    pub fn len(&self) -> usize {
        0
    }

    /// Whether no key is kept
    pub fn is_empty(&self) -> bool {
        true
    }
}

impl fmt::Debug for Throttle {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Throttle")
    }
}
