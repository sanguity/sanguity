//! Passkeys' checks: what a browser is asked, and whether its answer is right, as 0.4.2 does both with py_webauthn.
//!
//! A passkey is bound to the site's name, the host the browser shows: [`site`] takes it from the request's Origin.
//! [`Challenges`] holds each ceremony's challenge; [`made`] checks a new passkey and [`used`] one signing.

use std::collections::VecDeque;
use std::fmt;
use std::net::IpAddr;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use pycompat::json::{self, Object, Options, Value};
use pycompat::text::{lower, strip};
use store::rows::UserId;
use vault::base::encode_url;
use vault::password::{same, token_hash};

use crate::settings::checks::split_url;

pub mod cbor;
pub mod check;
pub mod cose;

pub use check::{Key, New, Used, asked_id, made, used};

/// The name a browser shows for the site a passkey is made for
const RP_NAME: &str = "Sanguity";
/// A challenge's length
const LENGTH: usize = 64;
/// How long a challenge waits for its answer
pub const TTL: Duration = Duration::from_secs(300);
/// The most challenges that wait for one account, or for one group of addresses
pub const PER_GROUP: usize = 100;
/// The most challenges that wait in all
pub const MOST: usize = 10_000;
/// The longest Origin read: a name has at most 253 characters
const ORIGIN_MOST: usize = 1024;
/// The transports a passkey can name
const TRANSPORTS: [&str; 7] = [
    "usb",
    "nfc",
    "ble",
    "smart-card",
    "internal",
    "cable",
    "hybrid",
];

/// Said where the passkey didn't check who holds it
pub const UNVERIFIED: &str = "Your passkey didn't check it's you: unlock it with its PIN, fingerprint or face when it \
                              asks, not just a touch, and try again.";
/// Said of a passkey the device still has but this server doesn't
pub const STALE: &str = "That passkey isn't registered here: it was probably removed under Settings → You → Sign-in \
                         and security. Delete it from this device's passkeys (or password manager), then try again; \
                         you can pick a passkey on another device, such as your phone.";
const NEEDS_SITE: &str =
    "Passkeys need the browser to say which site this is; reload the page and try again.";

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
    fn new(status: u16, message: impl Into<String>) -> Problem {
        Problem {
            status,
            message: message.into(),
            code: None,
            counted: true,
        }
    }

    fn coded(status: u16, message: &str, code: &'static str) -> Problem {
        Problem {
            code: Some(code),
            ..Problem::new(status, message)
        }
    }

    /// Something stored can't be read: never answered as if there were nothing
    fn unreadable(message: &str) -> Problem {
        Problem {
            counted: false,
            ..Problem::new(500, message)
        }
    }

    /// The challenge asked for isn't there for this
    fn too_long() -> Problem {
        Problem::coded(401, "That took too long. Try again.", "took_too_long")
    }

    /// The passkey isn't one of this server's: also what is said where none is stored under the id asked, and where the
    /// one used is gone as its session would start
    pub fn stale() -> Problem {
        Problem::coded(401, STALE, "passkey_unknown")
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
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Site")
    }
}

/// An address's host and its port as written
fn host_and_port(place: &str) -> (&str, &str) {
    let host = place.rsplit_once('@').map_or(place, |(_, host)| host);
    match host.split_once('[') {
        Some((_, inside)) => {
            let (host, after) = inside.split_once(']').unwrap_or((inside, ""));
            (host, after.split_once(':').map_or("", |(_, port)| port))
        }
        None => host.split_once(':').unwrap_or((host, "")),
    }
}

/// The address a text is, an IPv6 one with its zone too
fn address(host: &str) -> Option<IpAddr> {
    match host.split_once('%') {
        Some((before, zone)) if !zone.is_empty() && !zone.contains('%') => {
            before.parse().ok().map(IpAddr::V6)
        }
        Some(_) => None,
        None => host.parse().ok(),
    }
}

/// A page at this computer's own address: localhost (or a name under it), 127.x or ::1
fn own(host: &str) -> bool {
    match address(host) {
        Some(ip) => ip.to_canonical().is_loopback(),
        None => host == "localhost" || host.ends_with(".localhost"),
    }
}

/// The address to open for passkeys made at `rp_id`, said to a page of this scheme and place
fn at_place(rp_id: &str, scheme: &str, place: &str) -> String {
    if rp_id == "localhost" || rp_id.ends_with(".localhost") {
        let (host, port) = host_and_port(place);
        if !own(&lower(host)) {
            return format!("{rp_id} (on the computer it runs on)");
        }
        return match port.parse::<u16>() {
            Ok(port) if port > 0 => format!("{scheme}://{rp_id}:{port}"),
            _ => format!("{scheme}://{rp_id}"),
        };
    }
    format!("https://{rp_id}")
}

/// The addresses to open for the passkeys made at these names, said to a page at `origin`; empty for no names
fn at_all(made: &[String], origin: &str) -> String {
    let (scheme, place, _) = split_url(origin).unwrap_or_default();
    let all: Vec<String> = made
        .iter()
        .map(|rp_id| at_place(rp_id, &scheme, &place))
        .collect();
    all.join(" or ")
}

/// The site of a browser's Origin, or why passkeys can't work at that address. `made`: the names the account's passkeys
/// were made at, which a refusal names
pub fn site(origin: &str, made: &[String]) -> Result<Site, Problem> {
    let unsaid = || Problem::new(400, NEEDS_SITE);
    let origin = strip(origin);
    if origin.len() > ORIGIN_MOST {
        return Err(unsaid());
    }
    let (scheme, place, _) = split_url(origin).ok_or_else(unsaid)?;
    let host = lower(host_and_port(&place).0);
    if host.is_empty() {
        return Err(unsaid());
    }
    let at = || {
        let fallback = ["localhost".to_owned()];
        at_all(if made.is_empty() { &fallback } else { made }, origin)
    };
    if let Some(ip) = address(&host) {
        let how = if ip.to_canonical().is_loopback() || !made.is_empty() {
            format!("at {}", at())
        } else {
            "by its name (with HTTPS)".to_owned()
        };
        return Err(Problem::new(
            400,
            format!("Passkeys don't work at an IP address. Open Sanguity {how} to use one."),
        ));
    }
    if scheme != "https" && !own(&host) {
        let how = if made.is_empty() {
            "its https:// address".to_owned()
        } else {
            at()
        };
        return Err(Problem::new(
            400,
            format!("Passkeys need HTTPS. Open Sanguity at {how} to use one."),
        ));
    }
    Ok(Site {
        rp_id: host,
        origin: lower(&format!("{scheme}://{place}")),
    })
}

/// The refusal where an account has no passkey made at this page's address. `made`: where its passkeys were made;
/// `has_code`: whether it has an authenticator app
pub fn none_here(made: &[String], origin: &str, has_code: bool) -> Problem {
    let at = at_all(made, origin);
    let mut message = "None of your passkeys was made at this address.".to_owned();
    if !at.is_empty() {
        message.push_str(&format!(" Open Sanguity at {at} to use one"));
    }
    message.push_str(match (at.is_empty(), has_code) {
        (false, true) => ", or use your authenticator code.",
        (_, true) => " Use your authenticator code.",
        (false, false) => ".",
        (true, false) => "",
    });
    Problem::new(409, message)
}

/// A new account's handle for its passkeys: random, so it says nothing about the account. None where the system gives
/// no random bytes
pub fn new_handle() -> Option<String> {
    let mut bytes = [0_u8; 32];
    getrandom::fill(&mut bytes).ok()?;
    Some(bare(&bytes))
}

/// base64url without its padding
fn bare(bytes: &[u8]) -> String {
    encode_url(bytes).trim_end_matches('=').to_owned()
}

/// A passkey the account has, as stored: its id in base64url, and its transports as a JSON list
#[derive(Clone, Copy)]
pub struct Known<'a> {
    pub credential: &'a str,
    pub transports: Option<&'a str>,
}

fn object<const N: usize>(fields: [(&'static str, Value); N]) -> Value {
    let mut out = Object::with_capacity(N);
    for (name, value) in fields {
        out.insert(name, value);
    }
    Value::Object(out)
}

fn text(text: &str) -> Value {
    Value::Str(text.to_owned())
}

fn number(number: i64) -> Value {
    Value::Int(json::Int::Small(number))
}

/// The known transports of a stored list
fn transports(stored: Option<&str>) -> Vec<Value> {
    let options = Options {
        max_depth: 1,
        keep_decimals: false,
    };
    let read = stored.and_then(|stored| json::read(stored, &options).ok());
    let Some(Value::Array(list)) = read.map(|read| read.value) else {
        return Vec::new();
    };
    list.into_iter()
        .filter(|one| matches!(one, Value::Str(one) if TRANSPORTS.contains(&one.as_str())))
        .collect()
}

/// The passkeys as a browser is told of them. One whose id can't be read is left out; where none can be, that is an
/// error, as an empty list would mean any passkey
fn descriptors(known: &[Known<'_>]) -> Result<Value, Problem> {
    let described = known.iter().filter_map(|known| {
        let id = check::from_url(known.credential).filter(|id| !id.is_empty())?;
        let id = bare(&id);
        let mut fields = Object::with_capacity(3);
        fields.insert("id", Value::Str(id));
        fields.insert("type", text("public-key"));
        let transports = transports(known.transports);
        if !transports.is_empty() {
            fields.insert("transports", Value::Array(transports));
        }
        Some(Value::Object(fields))
    });
    let described: Vec<Value> = described.collect();
    if described.is_empty() && !known.is_empty() {
        return Err(Problem::unreadable(
            "This account's saved passkeys can't be read.",
        ));
    }
    Ok(Value::Array(described))
}

/// The options for `navigator.credentials.create`. `handle`: the account's, as stored; `has`: its passkeys at this site
pub fn options_to_make(
    rp_id: &str,
    username: &str,
    handle: &str,
    has: &[Known<'_>],
    challenge: &[u8],
) -> Result<Value, Problem> {
    let handle = check::from_url(handle)
        .filter(|handle| !handle.is_empty())
        .ok_or_else(|| {
            Problem::unreadable(
                "This account's passkey details can't be read, so no passkey can be added.",
            )
        })?;
    let algorithms = cose::Algorithm::TAKEN
        .map(|alg| object([("type", text("public-key")), ("alg", number(alg.number()))]));
    Ok(object([
        ("rp", object([("name", text(RP_NAME)), ("id", text(rp_id))])),
        (
            "user",
            object([
                ("id", Value::Str(bare(&handle))),
                ("name", text(username)),
                ("displayName", text(username)),
            ]),
        ),
        ("challenge", Value::Str(bare(challenge))),
        ("pubKeyCredParams", Value::Array(algorithms.into())),
        ("timeout", number(60000)),
        ("excludeCredentials", descriptors(has)?),
        (
            "authenticatorSelection",
            object([
                ("residentKey", text("required")),
                ("requireResidentKey", Value::Bool(true)),
                ("userVerification", text("required")),
            ]),
        ),
        ("attestation", text("none")),
    ]))
}

/// The options for `navigator.credentials.get`. `allow`: the account's passkeys at this site, none for any passkey the
/// browser holds
pub fn options_to_use(
    rp_id: &str,
    allow: &[Known<'_>],
    verify: bool,
    challenge: &[u8],
) -> Result<Value, Problem> {
    let verification = if verify { "required" } else { "preferred" };
    Ok(object([
        ("challenge", Value::Str(bare(challenge))),
        ("timeout", number(60000)),
        ("rpId", text(rp_id)),
        ("allowCredentials", descriptors(allow)?),
        ("userVerification", text(verification)),
    ]))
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

#[derive(Clone, Copy, PartialEq, Eq)]
enum Purpose {
    Make,
    SignIn,
    FreshCheck,
}

/// A challenge given out
pub struct Challenge {
    purpose: Purpose,
    user: Option<UserId>,
    /// What is stored of the ticket it is bound to
    ticket: Option<String>,
    verify: bool,
    bytes: [u8; LENGTH],
    site: Site,
}

impl Challenge {
    /// One as [`Challenges::issue`] makes it, of these bytes: a challenge that is answered was issued
    fn new(ceremony: Ceremony<'_>, bytes: [u8; LENGTH], site: &Site) -> Challenge {
        let (purpose, user, ticket, verify) = match ceremony {
            Ceremony::Make { user } => (Purpose::Make, Some(user), None, true),
            Ceremony::SecondStep { user, ticket } => {
                (Purpose::SignIn, Some(user), Some(token_hash(ticket)), false)
            }
            Ceremony::Alone { .. } => (Purpose::SignIn, None, None, true),
            Ceremony::FreshCheck { user } => (Purpose::FreshCheck, Some(user), None, true),
        };
        Challenge {
            purpose,
            user,
            ticket,
            verify,
            bytes,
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

    /// Whether it serves this, or why not
    fn serves(&self, wanted: For<'_>) -> Result<(), Problem> {
        let right = match wanted {
            For::Make(user) => self.purpose == Purpose::Make && self.user == Some(user),
            For::SignIn(_) => self.purpose == Purpose::SignIn,
            For::FreshCheck(user) => self.purpose == Purpose::FreshCheck && self.user == Some(user),
        };
        if !right {
            return Err(Problem::too_long());
        }
        if let (For::SignIn(sent), Some(bound)) = (wanted, &self.ticket)
            && !sent.is_some_and(|sent| {
                !sent.is_empty() && same(token_hash(sent).as_bytes(), bound.as_bytes())
            })
        {
            return Err(Problem::coded(
                401,
                "That took too long. Enter your password again.",
                "took_too_long_password",
            ));
        }
        Ok(())
    }
}

/// Its purpose alone
impl fmt::Debug for Challenge {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self.purpose {
            Purpose::Make => "Challenge(make)",
            Purpose::SignIn => "Challenge(sign in)",
            Purpose::FreshCheck => "Challenge(fresh check)",
        })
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

#[derive(PartialEq, Eq)]
enum Group {
    Account(UserId),
    Address(String),
}

struct Held {
    /// What is stored of the state
    state: String,
    group: Group,
    until: Instant,
    challenge: Challenge,
}

/// The challenges given out and not yet used, the oldest first. Each is used once. At most [`PER_GROUP`] wait for an
/// account or a group of addresses, and when [`MOST`] wait the adding group's own oldest goes first, then the oldest of
/// a group of addresses, and the oldest of all only where there is none
#[derive(Default)]
pub struct Challenges {
    held: Mutex<VecDeque<Held>>,
}

impl Challenges {
    fn held(&self) -> MutexGuard<'_, VecDeque<Held>> {
        // each change is whole before the next
        self.held.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// A new challenge for a ceremony at a site
    pub fn issue(
        &self,
        ceremony: Ceremony<'_>,
        site: &Site,
        now: Instant,
    ) -> Result<Given, Problem> {
        let mut challenge = [0_u8; LENGTH];
        let mut state = [0_u8; 32];
        getrandom::fill(&mut challenge)
            .and_then(|()| getrandom::fill(&mut state))
            .map_err(|_| {
                Problem::new(
                    500,
                    "The server couldn't start the passkey check. Try again.",
                )
            })?;
        let state = bare(&state);
        let group = match ceremony {
            Ceremony::Make { user }
            | Ceremony::SecondStep { user, .. }
            | Ceremony::FreshCheck { user } => Group::Account(user),
            Ceremony::Alone { group } => Group::Address(group.to_owned()),
        };
        let held_challenge = Challenge::new(ceremony, challenge, site);
        let verify = held_challenge.verify;

        let mut held = self.held();
        held.retain(|one| one.until > now);
        let mut mine = held.iter().filter(|one| one.group == group).count();
        while mine >= PER_GROUP || (held.len() >= MOST && mine > 0) {
            let Some(at) = held.iter().position(|one| one.group == group) else {
                break;
            };
            held.remove(at);
            mine -= 1;
        }
        // full: what no one signed in asked for goes first
        while held.len() >= MOST {
            let unsigned = held
                .iter()
                .position(|one| matches!(one.group, Group::Address(_)));
            held.remove(unsigned.unwrap_or(0));
        }
        held.push_back(Held {
            state: token_hash(&state),
            group,
            until: now + TTL,
            challenge: held_challenge,
        });
        Ok(Given {
            state,
            challenge,
            verify,
        })
    }

    /// The challenge a state was given for, which is used up by this whatever comes of it
    pub fn take(&self, state: &str, wanted: For<'_>, now: Instant) -> Result<Challenge, Problem> {
        let state = token_hash(state);
        let found = {
            let mut held = self.held();
            held.iter()
                .position(|one| one.state == state)
                .and_then(|at| held.remove(at))
        };
        let Some(found) = found.filter(|one| one.until > now) else {
            // not counted: a state can't be guessed, and is used up
            return Err(Problem {
                counted: false,
                ..Problem::too_long()
            });
        };
        found.challenge.serves(wanted)?;
        Ok(found.challenge)
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/passkey.rs"]
mod tests;
