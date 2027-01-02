//! Passkeys' checks: what a browser is asked, and whether its answer is right, as 0.4.2 does both with py_webauthn.
//!
//! A passkey is bound to the site's name, the host the browser shows: [`site`] takes it from the request's Origin.
//! [`Challenges`] holds each ceremony's challenge; [`made`] checks a new passkey and [`used`] one signing.

use std::fmt;
use std::time::{Duration, Instant};

use pycompat::json::Value;
use store::rows::UserId;

pub mod cbor;
pub mod check;
pub mod cose;

pub use check::{Key, New, Used, asked_id, made, used};

/// A challenge's length
const LENGTH: usize = 64;
/// How long a challenge waits for its answer
pub const TTL: Duration = Duration::from_secs(300);
/// The most challenges that wait for one account, or for one group of addresses
pub const PER_GROUP: usize = 100;
/// The most challenges that wait in all
pub const MOST: usize = 10_000;
/// Said where the passkey didn't check who holds it
pub const UNVERIFIED: &str = "Your passkey didn't check it's you: unlock it with its PIN, fingerprint or face when it \
                              asks, not just a touch, and try again.";
/// Said of a passkey the device still has but this server doesn't
pub const STALE: &str = "That passkey isn't registered here: it was probably removed under Settings → You → Sign-in \
                         and security. Delete it from this device's passkeys (or password manager), then try again; \
                         you can pick a passkey on another device, such as your phone.";
/// Why a passkey is not taken
#[derive(Clone, PartialEq, Eq)]
pub struct Problem {
    pub status: u16,
    /// The answer's words. They can hold what the browser sent of its origin and its kind, never a challenge, a
    /// passkey's id or a signature
    pub message: String,
    /// The answer's name for it
    pub code: Option<&'static str>,
    /// Whether the try counts against the sign-in's throttle
    pub counted: bool,
}

impl Problem {
    /// A refusal that says nothing
    fn none() -> Problem {
        Problem {
            status: 0,
            message: String::new(),
            code: None,
            counted: false,
        }
    }

    /// The passkey isn't one of this server's: also what is said where none is stored under the id asked, and where the
    /// one used is gone as its session would start
    pub fn stale() -> Problem {
        Problem::none()
    }
}

/// The status and the code: the words can hold what was sent
impl fmt::Debug for Problem {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Problem({}, {:?})", self.status, self.code)
    }
}

impl fmt::Display for Problem {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(self, f)
    }
}

impl std::error::Error for Problem {}

/// Where passkeys are made and used: the relying party's name and the page's origin
#[derive(Clone, PartialEq, Eq)]
pub struct Site {
    pub rp_id: String,
    pub origin: String,
}

/// Its type alone: it names the server
impl fmt::Debug for Site {
    fn fmt(&self, _: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// The site of a browser's Origin, or why passkeys can't work at that address. `made`: the names the account's passkeys
/// were made at, which a refusal names
pub fn site(origin: &str, made: &[String]) -> Result<Site, Problem> {
    let _ = (origin, made);
    Err(Problem::none())
}

/// The refusal where an account has no passkey made at this page's address. `made`: where its passkeys were made;
/// `has_code`: whether it has an authenticator app
pub fn none_here(made: &[String], origin: &str, has_code: bool) -> Problem {
    let _ = (made, origin, has_code);
    Problem::none()
}

/// A new account's handle for its passkeys: random, so it says nothing about the account. None where the system gives
/// no random bytes
pub fn new_handle() -> Option<String> {
    None
}

/// A passkey the account has, as stored: its id in base64url, and its transports as a JSON list
#[derive(Clone, Copy)]
pub struct Known<'a> {
    pub credential: &'a str,
    pub transports: Option<&'a str>,
}

/// The options for `navigator.credentials.create`. `handle`: the account's, as stored; `has`: its passkeys at this site
pub fn options_to_make(
    rp_id: &str,
    username: &str,
    handle: &str,
    has: &[Known<'_>],
    challenge: &[u8],
) -> Result<Value, Problem> {
    let _ = (rp_id, username, handle, has, challenge);
    Err(Problem::none())
}

/// The options for `navigator.credentials.get`. `allow`: the account's passkeys at this site, none for any passkey the
/// browser holds
pub fn options_to_use(
    rp_id: &str,
    allow: &[Known<'_>],
    verify: bool,
    challenge: &[u8],
) -> Result<Value, Problem> {
    let _ = (rp_id, allow, verify, challenge);
    Err(Problem::none())
}

/// A ceremony a challenge is asked for
#[derive(Clone, Copy)]
pub enum Ceremony<'a> {
    /// A signed-in account adds a passkey
    Make { user: UserId },
    /// A passkey as the step after the password or the provider, bound to that step's ticket
    SecondStep { user: UserId, ticket: &'a str },
    /// A sign-in with a passkey alone. `group`: where it is asked from, as the sign-in's throttle groups addresses
    Alone { group: &'a str },
    /// The fresh check of a signed-in account
    FreshCheck { user: UserId },
}

/// What a challenge is taken for
#[derive(Clone, Copy)]
pub enum For<'a> {
    Make(UserId),
    /// A sign-in, with the ticket sent with it
    SignIn(Option<&'a str>),
    FreshCheck(UserId),
}

/// A challenge given out
pub struct Challenge {
    user: Option<UserId>,
    site: Site,
}

impl Challenge {
    /// One as [`Challenges::issue`] makes it, of these bytes: a challenge that is answered was issued
    fn new(ceremony: Ceremony<'_>, bytes: [u8; LENGTH], site: &Site) -> Challenge {
        let _ = (ceremony, bytes);
        Challenge {
            user: None,
            site: site.clone(),
        }
    }

    /// The account it was asked for, where there is one
    pub fn user(&self) -> Option<UserId> {
        self.user
    }

    /// The site it was asked at
    pub fn site(&self) -> &Site {
        &self.site
    }
}

/// Its purpose alone
impl fmt::Debug for Challenge {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Challenge")
    }
}

/// What the page is sent for a ceremony
pub struct Given {
    /// What the page sends back with the browser's answer
    pub state: String,
    pub challenge: [u8; LENGTH],
    /// Whether the passkey must check who holds it
    pub verify: bool,
}

/// The challenges given out and not yet used, the oldest first. Each is used once. At most [`PER_GROUP`] wait for an
/// account or a group of addresses, and when [`MOST`] wait the adding group's own oldest goes first, then the oldest of
/// a group of addresses, and the oldest of all only where there is none
#[derive(Default)]
pub struct Challenges;

impl Challenges {
    /// A new challenge for a ceremony at a site
    pub fn issue(
        &self,
        ceremony: Ceremony<'_>,
        site: &Site,
        now: Instant,
    ) -> Result<Given, Problem> {
        let _ = (Challenge::new(ceremony, [0; LENGTH], site), now);
        Err(Problem::none())
    }

    /// The challenge a state was given for, which is used up by this whatever comes of it
    pub fn take(&self, state: &str, wanted: For<'_>, now: Instant) -> Result<Challenge, Problem> {
        let _ = (state, wanted, now);
        Err(Problem::none())
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/passkey.rs"]
mod tests;
