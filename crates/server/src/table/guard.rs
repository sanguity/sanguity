//! What is asked of every request before its route runs, in its order: the address it was sent to, the mode's
//! verdict, the demo's count, for a change the cross-site check, the body's depth and size and an update's freeze;
//! then the body as JSON, who is signed in and what they may, the shape, and the role on the profile

use std::io::{self, Read as _};
use std::net::{IpAddr, Ipv6Addr, SocketAddr};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use actions::{ActionError, Denied};
use bytes::Bytes;
use http::header::{
    ALLOW, CACHE_CONTROL, CONNECTION, CONTENT_DISPOSITION, CONTENT_LENGTH, CONTENT_TYPE, LOCATION,
    REFERRER_POLICY, RETRY_AFTER, X_CONTENT_TYPE_OPTIONS, X_FRAME_OPTIONS,
};
use http::{HeaderMap, HeaderName, HeaderValue};
use pycompat::json::{Int, Object, Value};
use pycompat::text::{lower, strip};
use store::error::StoreError;
use store::rows::login::{Signed, TokenHash};
use store::rows::people::{Role, is_admin, role_of};
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use super::modes::{self, Mode};
use super::once::{Begin, Key, Let, LetIn, StillIn};
use super::{Ask, Body, Gate, Ids, Of, Route, Still, Verdict, all, find, matched};
use crate::app::{Admitted, App, SAVING};
use crate::fail::Fail;
use crate::http::conn::BodyReader;
use crate::http::reply::{Reply, Sent};
use crate::http::req::{Listener, M, Query, Req};

/// A request's body as it arrives, held to the most its path takes
pub trait Incoming: io::Read {
    fn cap(&mut self, most: u64);
}

impl Incoming for BodyReader {
    fn cap(&mut self, most: u64) {
        BodyReader::cap(self, most);
    }
}

/// How long the install's public addresses are kept once read
pub const KEPT: Duration = Duration::from_secs(2);

/// The install's public addresses as last read, kept so that a request to a public name need not read every setting
pub struct Names {
    keep: Duration,
    kept: Mutex<Kept>,
}

#[derive(Default)]
struct Kept {
    /// How often they were dropped: a read from before a drop is not kept
    dropped: u64,
    read: Option<(Instant, Vec<String>)>,
}

impl Default for Names {
    fn default() -> Self {
        Names::kept_for(KEPT)
    }
}

impl Names {
    /// Kept for another time than the server's
    pub fn kept_for(keep: Duration) -> Names {
        Names {
            keep,
            kept: Mutex::default(),
        }
    }

    /// How long they are kept
    pub fn keep(&self) -> Duration {
        self.keep
    }

    /// Drops what is kept: a setting has changed
    pub fn forget(&self) {
        let mut kept = self.kept();
        kept.dropped += 1;
        kept.read = None;
    }

    /// What is kept, while it is; else how often it has been dropped, which [`Names::keep_read`] takes
    fn fresh(&self) -> Result<Vec<String>, u64> {
        let kept = self.kept();
        match &kept.read {
            Some((at, origins)) if at.elapsed() < self.keep => Ok(origins.clone()),
            _ => Err(kept.dropped),
        }
    }

    /// Keeps what was read, unless it was dropped since the read began
    fn keep_read(&self, since: u64, origins: &[String]) {
        let mut kept = self.kept();
        if kept.dropped == since {
            kept.read = Some((Instant::now(), origins.to_vec()));
        }
    }

    fn kept(&self) -> MutexGuard<'_, Kept> {
        // each change is one assignment
        self.kept.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// Someone signed in, and what is still asked of them
pub struct Sign {
    pub signed: Signed,
    /// What is stored of the session's token
    pub token: TokenHash,
    /// A password change is pending
    pub password_due: bool,
    /// Two-factor sign-in is required, and neither the account nor this sign-in has it
    pub second_step_due: bool,
    /// An admin's own second step is required and missing
    pub admin_step_due: bool,
}

/// What was refused, for the security log
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Noted<'a> {
    /// A request sent to a name that is none of this server's
    Host(&'a str, &'a str),
    /// A route that looks its profile up itself answered without having asked a role
    Unasked(&'static str),
    /// A change that did not come from this site, and the origin it named
    CrossSite(&'a str),
    /// An admin's route asked by someone who may not: what was missing
    Admin(UserId, &'static str),
    /// A profile asked of someone without the role
    Role {
        user: UserId,
        profile: ProfileId,
        need: Role,
        has: Option<Role>,
    },
}

/// What the guard asks of the server's other parts
pub trait Others: Send + Sync {
    /// Whether this is the public demo
    fn demo(&self) -> bool;
    /// The sharing port's own address, empty where none is set
    fn sharing_address(&self) -> &str;
    /// The address of this server that the request reached, where it is known
    fn address(&self, req: &Req) -> Option<SocketAddr>;
    /// Who the request is signed in as; None where it is no one
    fn signed(&self, app: &App, req: &Req) -> Result<Option<Sign>, Fail>;
    /// Asked under the write lock: is the session still there and its account enabled?
    fn holds(&self, read: &Read<'_>, who: &Signed) -> Result<(), ActionError>;
    /// A body by its content type, asked before anyone's session: what can't be read is refused here
    fn came(&self, content_type: Option<&[u8]>, body: &[u8]) -> Result<Came, Fail>;
    /// A whole number as a path or a query writes one
    fn number(&self, text: &str) -> Option<i64>;
    /// The path, the query and the body held to the route's shape, asked after the session and before the role: the
    /// body as the route takes it
    fn ask(&self, route: &Route, ids: &Ids, query: &Query, came: Came) -> Result<Value, Fail>;
    /// Counts a request of the demo's; the seconds to wait where its address is over its count
    fn count(&self, ip: IpAddr, preview: bool) -> Option<u32>;
    /// Writes a refusal in the security log
    fn note(&self, app: &App, req: &Req, what: Noted<'_>);
}

/// A body as it came
pub enum Came {
    /// None, or an empty one
    Nothing,
    Json(Value),
    /// One whose content type isn't JSON, which no shape takes
    Other,
}

/// A request that passed
pub struct Passed {
    /// None: a page or one of its files, outside `/api/`
    pub route: Option<&'static Route>,
    pub ids: Ids,
    pub who: Option<Sign>,
    /// The profile the route's role was asked on
    pub profile: Option<ProfileId>,
    /// The body, held to the route's shape
    pub sent: Value,
    pub let_in: Let,
    pub mode: Mode,
    /// The demo renders it without saving: it waits for a place to render
    pub preview: bool,
    /// A change counted until this is dropped
    pub admitted: Option<Admitted>,
}

const GB: u64 = 1 << 30;
const MB: u64 = 1 << 20;
const KB: u64 = 1 << 10;
/// What most of the API takes, and what is read whole before a route runs
const WHOLE: u64 = 64 * KB;

const NOT_SIGNED_IN: &str = "Not signed in.";
const HOST_REFUSED: &str = "This address isn't one of this server's.";
const CROSS_SITE: &str = "Request refused (cross-site check).";
const TOO_DEEP: &str = "That request is nested too deeply to be read.";
const TOO_MUCH: &str = "That's more than this address takes.";
const BROKE_OFF: &str = "The request's body didn't all arrive.";
const NOT_ADMIN: &str = "Only an admin can do that.";
const NO_PROFILE: &str = "No such profile.";
const SAVING_ELSE: &str = "Something else is being saved. Try again in a moment.";
const UNREADABLE: &str = "Your access couldn't be read just now, so nothing was done. Try again.";

/// The methods a path takes on the port clients reach directly (None: any), and the most a request to it sends
fn rule(path: &str) -> (Option<&'static [M]>, u64) {
    const GET: Option<&[M]> = Some(&[M::Get, M::Head]);
    // as the patterns' `$`, which takes a last line feed too
    let whole = path.strip_suffix('\n').unwrap_or(path);
    let parts: Vec<&str> = whole.split('/').collect();
    let number = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    match parts.as_slice() {
        ["", "api", "profiles", p, "calendar.ics"] if number(p) => (GET, KB),
        ["", "api", "share", "view"] => (Some(&[M::Post]), KB),
        ["", "api", "profiles", p, "uploads", up, "files"] if number(p) && number(up) => {
            (None, 4 * GB)
        }
        ["", "api", "profiles", p, "journal", "photos"] if number(p) => (None, 25 * MB),
        ["", "api", "profiles", p, "insurance", "read"] if number(p) => (None, 25 * MB),
        [
            "",
            "api",
            "profiles",
            p,
            "insurance",
            plan,
            "front" | "back",
        ] if number(p) && number(plan) => (None, 25 * MB),
        ["", "api", "settings", "install", "ocr", "languages", file] if language(file) => {
            (Some(&[M::Put]), 65 * MB)
        }
        _ if path.starts_with("/api/") => (None, WHOLE),
        _ => (GET, 0),
    }
}

fn language(file: &str) -> bool {
    file.strip_suffix(".traineddata").is_some_and(|code| {
        (3..=16).contains(&code.len()) && code.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
    })
}

/// The most a request to this path sends
pub fn cap(path: &str) -> u64 {
    rule(path).1
}

/// A refusal, as its status, its words and the code beside them
fn fail(status: u16, words: &str, code: Option<&'static str>) -> Fail {
    Fail {
        code,
        ..Fail::said(status, words)
    }
}

/// The answer of a refusal
pub fn said(refused: &Fail) -> Reply {
    let mut body = Object::new();
    body.insert("detail".to_owned(), refused.detail.clone());
    if let Some(code) = refused.code {
        body.insert("code".to_owned(), Value::Str(code.to_owned()));
    }
    if let Some(Value::Object(more)) = refused.more.as_deref() {
        for (name, value) in more.iter() {
            body.insert(name.clone(), value.clone());
        }
    }
    let mut reply = Reply::json(refused.status, &Value::Object(body));
    if let Some(seconds) = refused.retry {
        reply
            .headers
            .insert(RETRY_AFTER, HeaderValue::from(seconds));
    }
    reply
}

/// A short answer in plain words
fn plain(status: u16, words: &'static str) -> Reply {
    let mut headers = HeaderMap::new();
    let text = HeaderValue::from_static("text/plain; charset=utf-8");
    headers.insert(CONTENT_TYPE, text);
    headers.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    Reply {
        status,
        headers,
        out: Sent::Bytes(Bytes::from_static(words.as_bytes())),
    }
}

/// The port clients reach directly refuses this itself, and for a body too large ends the connection
fn refused_at_the_door(status: u16, words: &'static str) -> Reply {
    let mut reply = plain(status, words);
    let sniff = HeaderValue::from_static("nosniff");
    reply.headers.insert(X_CONTENT_TYPE_OPTIONS, sniff);
    if status == 413 {
        let close = HeaderValue::from_static("close");
        reply.headers.insert(CONNECTION, close);
    }
    reply
}

/// The headers every `/api/` answer has
pub fn api_headers(mut reply: Reply) -> Reply {
    let headers = &mut reply.headers;
    let private = headers
        .get(CACHE_CONTROL)
        .is_some_and(|value| value.as_bytes().starts_with(b"private"));
    // a calendar feed may be kept by the calendar app itself
    if !private {
        headers.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    }
    let mut unless_set = |name: HeaderName, value: &'static str| {
        headers
            .entry(name)
            .or_insert(HeaderValue::from_static(value));
    };
    unless_set(X_FRAME_OPTIONS, "DENY");
    // an answer opened directly is downloaded, never shown as a page
    unless_set(CONTENT_DISPOSITION, "attachment; filename=\"api.json\"");
    headers.insert(X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    headers.insert(REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    let robots = HeaderValue::from_static("noindex, nofollow");
    headers.insert("x-robots-tag", robots);
    reply
}

/// As much of what a request carried as the log holds
fn cut(text: &str) -> String {
    text.chars().take(200).collect()
}

/// A header's bytes as text, a byte a character
fn text(value: Option<&HeaderValue>) -> String {
    let bytes = value.map(HeaderValue::as_bytes).unwrap_or_default();
    bytes.iter().map(|&b| char::from(b)).collect()
}

fn header(req: &Req, name: &str) -> String {
    text(req.headers.get(name))
}

/// The names a reverse proxy says it was reached at: the main port alone believes it
fn forwarded_hosts(req: &Req) -> String {
    match req.listener {
        Listener::Main => header(req, "x-forwarded-host"),
        Listener::Https | Listener::Sharing | Listener::Receiver => String::new(),
    }
}

/// Names only this network can mean, never one a page elsewhere can point at this server
const LOCAL_NAMES: [&str; 6] = [
    ".localhost",
    ".local",
    ".lan",
    ".home",
    ".home.arpa",
    ".internal",
];

/// The name in a `Host` value, without its port or a last dot, where it is one that has to be a public address's: not
/// an IP address, not a name of this network's and not one without a dot
fn public_name(value: &str) -> Option<String> {
    let value = lower(strip(value));
    if value.is_empty() || value.starts_with('[') {
        return None;
    }
    let name = match value.split_once(':') {
        Some((name, port)) if !port.contains(':') => name,
        _ => &value,
    }
    .trim_end_matches('.');
    let local = LOCAL_NAMES.iter().any(|end| name.ends_with(end));
    (name.parse::<IpAddr>().is_err() && name.contains('.') && !local).then(|| name.to_owned())
}

/// The name in an origin such as `https://name:8443`
fn origin_name(origin: &str) -> String {
    let after = origin.split_once("://").map_or(origin, |(_, rest)| rest);
    let at = after.split(['/', '?', '#']).next().unwrap_or_default();
    let at = at.rsplit('@').next().unwrap_or_default();
    let name = match at.strip_prefix('[') {
        Some(six) => six.split(']').next(),
        None => at.split(':').next(),
    };
    lower(name.unwrap_or_default().trim_end_matches('.'))
}

/// The public addresses in force, and whether they are unknown
fn public_origins(app: &App) -> (Vec<String>, bool) {
    let since = match app.names.fresh() {
        Ok(origins) => return (origins, false),
        Err(since) => since,
    };
    // the settings are read with nothing held here
    let mut settings = actions::settings::install_in_force(&app.desk);
    let origins: Vec<String> = match settings.values.remove("host.publicOrigins") {
        Some(Value::Array(list)) => list
            .into_iter()
            .filter_map(|one| match one {
                Value::Str(origin) => Some(origin),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    // addresses that aren't known, or were read before because they can't be now, are asked for again, and so count the
    // moment they can be read
    if !settings.origins_unread && !settings.older {
        app.names.keep_read(since, &origins);
    }
    (origins, settings.origins_unread)
}

/// The name a request was sent to, where it is none of this server's. A page at a name of its own, pointed at this
/// server's address, is same-site to itself: so once public addresses are set, no other public name is answered
fn foreign_name(app: &App, others: &dyn Others, req: &Req) -> Option<String> {
    let forwarded = forwarded_hosts(req);
    let mut names = std::iter::once(header(req, "host"))
        .chain(forwarded.split(',').map(str::to_owned))
        .filter_map(|value| public_name(&value))
        .peekable();
    // the settings are read only where a name has to be one of theirs
    names.peek()?;
    let (origins, unread) = match req.listener {
        // its own address stands in for the public ones: a list even when empty, so that no public name passes
        Listener::Sharing => (vec![others.sharing_address().to_owned()], false),
        _ => public_origins(app),
    };
    if origins.is_empty() && !unread {
        return None;
    }
    let own: Vec<String> = origins.iter().map(|origin| origin_name(origin)).collect();
    names.find(|name| !own.contains(name))
}

/// Whether the origin a browser names is this site: the host it reached, the one a proxy says it served, or a public
/// address
fn same_site(app: &App, others: &dyn Others, req: &Req, origin: &str) -> bool {
    let origin = lower(origin);
    let origin = origin.trim_end_matches('/');
    // browsers leave default ports out of Origin
    let plain = |host: &str| {
        let host = host.strip_suffix(":443").unwrap_or(host);
        host.strip_suffix(":80").unwrap_or(host).to_owned()
    };
    let host = plain(origin.split_once("://").map_or(origin, |(_, rest)| rest));
    let served = forwarded_hosts(req);
    let mut seen = std::iter::once(lower(&header(req, "host"))).chain(
        served
            .split(',')
            .map(|one| lower(strip(one)))
            .filter(|one| !one.is_empty()),
    );
    if seen.any(|one| plain(&one) == host) {
        return true;
    }
    match req.listener {
        Listener::Sharing => origin == others.sharing_address(),
        _ => public_origins(app).0.iter().any(|one| one == origin),
    }
}

/// UTF-8 in which half a surrogate pair may be written, each read as the mark for what is no character; None where it
/// is no text
fn utf8_text(mut bytes: &[u8]) -> Option<String> {
    let mut text = String::new();
    loop {
        let error = match std::str::from_utf8(bytes) {
            Ok(rest) => {
                text.push_str(rest);
                return Some(text);
            }
            Err(error) => error,
        };
        let (good, bad) = bytes.split_at_checked(error.valid_up_to())?;
        text.push_str(std::str::from_utf8(good).unwrap_or_default());
        let [0xED, 0xA0..=0xBF, 0x80..=0xBF, rest @ ..] = bad else {
            return None;
        };
        text.push(char::REPLACEMENT_CHARACTER);
        bytes = rest;
    }
}

/// The text of a body as Python reads JSON's bytes, by the zeros and marks at its start; half a surrogate pair is read
/// as the mark for what is no character. None where it is no text
fn json_text(bytes: &[u8]) -> Option<String> {
    let wide = |bytes: &[u8], size: usize, big: bool| -> Option<String> {
        let units = bytes.chunks(size).map(|unit| {
            let joined = |n: u32, &b: &u8| n << 8 | u32::from(b);
            let whole = unit.len() == size;
            whole.then(|| match big {
                true => unit.iter().fold(0, joined),
                false => unit.iter().rev().fold(0, joined),
            })
        });
        let units: Vec<u32> = units.collect::<Option<_>>()?;
        if size == 4 {
            let character = |n| match n {
                0xD800..=0xDFFF => Some(char::REPLACEMENT_CHARACTER),
                n => char::from_u32(n),
            };
            return units.into_iter().map(character).collect();
        }
        let halves = units.into_iter().filter_map(|n| u16::try_from(n).ok());
        let characters = char::decode_utf16(halves);
        Some(
            characters
                .map(|one| one.unwrap_or(char::REPLACEMENT_CHARACTER))
                .collect(),
        )
    };
    match bytes {
        [0, 0, 0xfe, 0xff, rest @ ..] => wide(rest, 4, true),
        [0xff, 0xfe, 0, 0, rest @ ..] => wide(rest, 4, false),
        [0xfe, 0xff, rest @ ..] => wide(rest, 2, true),
        [0xff, 0xfe, rest @ ..] => wide(rest, 2, false),
        [0, 0, _, _, ..] => wide(bytes, 4, true),
        [_, 0, 0, 0, ..] => wide(bytes, 4, false),
        [0, _, ..] => wide(bytes, 2, true),
        [_, 0, ..] => wide(bytes, 2, false),
        _ => utf8_text(bytes),
    }
}

/// How deep a JSON body may nest
const DEEPEST: i64 = 100;

/// Whether a body is JSON nested too deeply, counted before anything parses it
fn too_deep(bytes: &[u8]) -> bool {
    let Some(text) = json_text(bytes) else {
        return false;
    };
    let (mut depth, mut inside, mut escaped) = (0_i64, false, false);
    for c in text.chars() {
        match c {
            _ if escaped => escaped = false,
            '\\' if inside => escaped = true,
            '"' => inside = !inside,
            '[' | '{' if !inside => depth += 1,
            ']' | '}' if !inside => depth -= 1,
            _ => {}
        }
        if depth > DEEPEST {
            return true;
        }
    }
    false
}

/// The whole body of a route that takes no more than what is read whole
fn read_whole(body: &mut dyn Incoming) -> Result<Vec<u8>, Reply> {
    let mut bytes = Vec::new();
    let mut some = body.take(WHOLE + 1);
    if some.read_to_end(&mut bytes).is_err() {
        // the connection answers by what stopped it, whatever is said here
        return Err(said(&fail(400, BROKE_OFF, None)));
    }
    if bytes.len() as u64 > WHOLE {
        return Err(said(&fail(413, TOO_MUCH, None)));
    }
    Ok(bytes)
}

/// The refusal of a mode's verdict, or None to let the request through
fn turned_away(app: &App, mode: Mode, verdict: Verdict) -> Option<Reply> {
    let through = match mode {
        Mode::Updating => verdict != Verdict::ReadOnly,
        _ => matches!(verdict, Verdict::Allow | Verdict::Preview),
    };
    if through {
        return None;
    }
    Some(match mode {
        Mode::Updating => updating(app),
        Mode::Demo if verdict == Verdict::ReadOnly => said(&fail(
            403,
            "This is a read-only demo: nothing you change is saved.",
            Some("demo_read_only"),
        )),
        _ => not_found(mode),
    })
}

/// A mode's answer for what it doesn't serve
fn not_found(mode: Mode) -> Reply {
    match mode {
        // the share link's own, so that a route that isn't there and a link that isn't answer alike
        Mode::Sharing => plain(404, "Not found.\n"),
        _ => said(&fail(404, "Not found.", None)),
    }
}

fn updating(app: &App) -> Reply {
    let to = app.freeze.frozen().map(|frozen| frozen.to);
    let to = to.as_deref().unwrap_or("a new version");
    let words = format!("Sanguity is updating to {to}. Try again in a few minutes.");
    said(&Fail {
        retry: Some(60),
        ..fail(503, &words, Some("updating"))
    })
}

/// The method a 405 names for a path of one of these, where it is not the first of `GET`, `POST`, `PUT`, `PATCH`,
/// `DELETE` that the path takes: the Python server names the method of the route it registered first
const NAMED_FIRST: [(&str, M); 14] = [
    ("/api/profiles/{pid}", M::Delete),
    ("/api/users/{uid}", M::Delete),
    ("/api/profiles/{pid}/insurance/{iid}/{side}", M::Put),
    ("/api/profiles/{pid}/settings/reset", M::Put),
    ("/api/sessions/revoke-others", M::Delete),
    ("/api/settings/install/about", M::Put),
    ("/api/settings/install/backups-logging", M::Put),
    ("/api/settings/install/defaults/effects", M::Put),
    ("/api/settings/install/instance", M::Put),
    ("/api/settings/install/notify", M::Put),
    ("/api/settings/install/reset", M::Put),
    ("/api/settings/install/restart", M::Put),
    ("/api/settings/user/reset", M::Put),
    ("/api/settings/user/sections", M::Put),
];

const METHODS: [(M, &str); 5] = [
    (M::Get, "GET"),
    (M::Post, "POST"),
    (M::Put, "PUT"),
    (M::Patch, "PATCH"),
    (M::Delete, "DELETE"),
];

/// `%XX` for each byte that can't stand in an address as it is; `safe` are the marks that can
fn quoted(text: &str, safe: &str) -> String {
    let mut out = String::new();
    for &byte in text.as_bytes() {
        let c = char::from(byte);
        if byte.is_ascii_alphanumeric() || "_.-~".contains(c) || safe.contains(c) {
            out.push(c);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// Whether a `Host` value is one the Python server makes an address of: a name of the characters an address takes, or
/// an IPv6 address or a later kind in brackets, and perhaps a port
fn host_is_valid(host: &str) -> bool {
    const MARKS: &str = "._~!$&'()*+,;=-";
    let plain = |c: char| c.is_ascii_alphanumeric() || MARKS.contains(c);
    let (inside, port) = match host.strip_prefix('[') {
        Some(rest) => {
            let Some((inside, after)) = rest.split_once(']') else {
                return false;
            };
            let later = inside.strip_prefix(['v', 'V']).is_some_and(|rest| {
                // the `v` itself is a small one
                inside.starts_with('v')
                    && rest.split_once('.').is_some_and(|(version, address)| {
                        !version.is_empty()
                            && version.bytes().all(|b| b.is_ascii_hexdigit())
                            && !address.is_empty()
                            && address.chars().all(|c| plain(c) || c == ':')
                    })
            });
            if !(later || inside.parse::<Ipv6Addr>().is_ok()) {
                return false;
            }
            let port = match after.strip_prefix(':') {
                Some(port) => Some(port),
                None if after.is_empty() => None,
                None => return false,
            };
            (None, port)
        }
        None => match host.split_once(':') {
            Some((name, port)) => (Some(name), Some(port)),
            None => (Some(host), None),
        },
    };
    let named =
        inside.is_none_or(|name| !name.is_empty() && name.chars().all(|c| plain(c) || c == '%'));
    let numbered = port.is_none_or(|port| {
        let digits = !port.is_empty() && port.bytes().all(|b| b.is_ascii_digit());
        let port = port.trim_start_matches('0');
        digits && (port.is_empty() || port.parse::<u16>().is_ok())
    });
    named && numbered
}

/// The address a request is sent on to starts with: the name it was sent to, where that is one an address can hold,
/// else the server's own address; nothing where neither is there
fn origin_of(others: &dyn Others, req: &Req) -> String {
    let (scheme, usual) = if req.https {
        ("https", 443)
    } else {
        ("http", 80)
    };
    let host = header(req, "host");
    if host_is_valid(&host) {
        return format!("{scheme}://{host}");
    }
    let Some(at) = others.address(req) else {
        return String::new();
    };
    let name = match at.ip() {
        IpAddr::V4(ip) => ip.to_string(),
        IpAddr::V6(ip) => format!("[{ip}]"),
    };
    if at.port() == usual {
        format!("{scheme}://{name}")
    } else {
        format!("{scheme}://{name}:{}", at.port())
    }
}

/// The answer where no route takes the request: another method does, or the path with or without a last slash, or
/// nothing
fn lost(others: &dyn Others, req: &Req) -> Reply {
    let mut taken = METHODS
        .iter()
        .filter_map(|&(m, name)| find(m, &req.path).map(|(route, _)| (name, route.at.1)));
    if let Some((first, template)) = taken.next() {
        let named = NAMED_FIRST
            .iter()
            .find(|(held, _)| matched(held, &req.path).is_some());
        let name = named
            .and_then(|(_, m)| METHODS.iter().find(|(held, _)| held == m))
            .map_or(first, |(_, name)| name);
        let both = super::HEAD_TOO.contains(&template);
        let name = if both { "GET, HEAD" } else { name };
        let mut reply = said(&fail(405, "Method Not Allowed", None));
        reply.headers.insert(ALLOW, HeaderValue::from_static(name));
        return reply;
    }
    let other = match req.path.strip_suffix('/') {
        Some(_) => req.path.trim_end_matches('/').to_owned(),
        None => format!("{}/", req.path),
    };
    if all().any(|route| matched(route.at.1, &other).is_some()) {
        // `?`, `#` and `\` are the path's own here, and so escaped
        let path = quoted(&other, "/:%=@[]!$&'()*+,;");
        let mut to = origin_of(others, req) + &path;
        for (n, (name, value)) in req.query.0.iter().enumerate() {
            let (name, value) = (quoted(name, ""), quoted(value, ""));
            to.push(if n == 0 { '?' } else { '&' });
            to.push_str(&format!("{name}={value}"));
        }
        // every part of it is one a header holds
        if let Ok(to) = HeaderValue::from_str(&to) {
            let mut headers = HeaderMap::new();
            headers.insert(LOCATION, to);
            return Reply {
                status: 307,
                headers,
                out: Sent::Nothing,
            };
        }
    }
    said(&fail(404, "Not Found", None))
}

fn rank(role: Role) -> u8 {
    match role {
        Role::Viewer => 1,
        Role::Editor => 2,
        Role::Owner => 3,
    }
}

fn named(role: Role) -> &'static str {
    match role {
        Role::Viewer => "viewer",
        Role::Editor => "editor",
        Role::Owner => "owner",
    }
}

/// The account's role on the profile, asked of the store now
fn role_now(app: &App, user: UserId, profile: ProfileId) -> Result<Option<Role>, Fail> {
    let read = app.desk.store().read(|r| role_of(r, user, profile));
    read.map_err(|error: StoreError| match error {
        StoreError::Busy => Fail {
            retry: Some(5),
            ..fail(503, SAVING_ELSE, None)
        },
        _ => fail(503, UNREADABLE, None),
    })
}

/// A refusal, and what the log says of it
type Refused = (Fail, Option<Noted<'static>>);

/// The account has the role on the profile. One not shared with it is not found, so that it is not given away
fn on_profile(app: &App, user: UserId, profile: ProfileId, need: Role) -> Result<(), Refused> {
    let has = role_now(app, user, profile).map_err(|refused| (refused, None))?;
    if has.is_some_and(|has| rank(has) >= rank(need)) {
        return Ok(());
    }
    let what = Noted::Role {
        user,
        profile,
        need,
        has,
    };
    let refused = match has {
        None => fail(404, NO_PROFILE, None),
        Some(_) => {
            let words = format!("This needs the {} role on this profile.", named(need));
            fail(403, &words, None)
        }
    };
    Err((refused, Some(what)))
}

/// For a route that looks a profile up itself: its role is asked, and kept among what let the request in
pub fn may(app: &App, ask: &mut Ask<'_>, profile: ProfileId, need: Role) -> Result<(), Fail> {
    let user = ask.who.as_ref().map(|who| who.user);
    let user = user.ok_or_else(|| fail(401, NOT_SIGNED_IN, Some("not_signed_in")))?;
    if let Err((refused, what)) = on_profile(app, user, profile, need) {
        ask.noted = what;
        return Err(refused);
    }
    ask.let_in.role(profile, need);
    Ok(())
}

/// The log's lines of access that ended while a request waited for the write lock
type Ended = Mutex<Vec<Noted<'static>>>;

fn ended(log: &Ended, what: Noted<'static>) {
    // one push at a time
    log.lock()
        .unwrap_or_else(PoisonError::into_inner)
        .push(what);
}

/// What an action asks under the write lock: the session, and all that let the request in
fn still_under_lock(
    others: &dyn Others,
    who: &Signed,
    let_in: &Let,
    read: &Read<'_>,
    log: &Ended,
) -> Result<(), ActionError> {
    if let_in.admin {
        // an admin is told the same whichever way their access ended; what can't be told is said as it is
        match others.holds(read, who) {
            Ok(()) if is_admin(read, who.user)? => {}
            Ok(()) | Err(ActionError::Denied(_)) => {
                ended(log, Noted::Admin(who.user, "admin"));
                return Err(Denied::NotAdmin.into());
            }
            Err(other) => return Err(other),
        }
    } else {
        others.holds(read, who)?;
    }
    roles_hold(read, who.user, let_in, Some(log))
}

fn roles_hold(
    read: &Read<'_>,
    user: UserId,
    let_in: &Let,
    log: Option<&Ended>,
) -> Result<(), ActionError> {
    for &(profile, need) in &let_in.roles {
        let has = role_of(read, user, profile)?;
        if has.is_some_and(|has| rank(has) >= rank(need)) {
            continue;
        }
        if let Some(log) = log {
            let what = Noted::Role {
                user,
                profile,
                need,
                has,
            };
            ended(log, what);
        }
        return Err(match has {
            None => Denied::NoProfile.into(),
            Some(_) => Denied::NeedsRole(need).into(),
        });
    }
    Ok(())
}

/// Whether what let an earlier request in holds for this one's sender now
struct Now<'a> {
    app: &'a App,
    user: UserId,
}

impl StillIn for Now<'_> {
    fn still(&self, let_in: &Let) -> bool {
        let read = self.app.desk.store().read(|r| {
            let admin = !let_in.admin || is_admin(r, self.user)?;
            Ok::<_, ActionError>(admin && roles_hold(r, self.user, let_in, None).is_ok())
        });
        matches!(read, Ok(true))
    }
}

/// Who a route's gate lets in
fn gate(
    app: &App,
    others: &dyn Others,
    req: &Req,
    mode: Mode,
    asked: Gate,
) -> Result<Option<Sign>, Fail> {
    if asked == Gate::None {
        return Ok(None);
    }
    let signed_out = || fail(401, NOT_SIGNED_IN, Some("not_signed_in"));
    // no cookie is read on the sharing port
    if mode == Mode::Sharing {
        return Err(signed_out());
    }
    let who = others.signed(app, req)?.ok_or_else(signed_out)?;
    if asked != Gate::Any && who.password_due {
        return Err(fail(403, "password_change_required", None));
    }
    if matches!(asked, Gate::User | Gate::Admin) && who.second_step_due {
        return Err(fail(403, "two_factor_required", None));
    }
    if asked == Gate::Admin {
        let refused = |need, words| {
            others.note(app, req, Noted::Admin(who.signed.user, need));
            fail(403, words, None)
        };
        if !who.signed.admin {
            return Err(refused("admin", NOT_ADMIN));
        }
        if who.admin_step_due {
            return Err(refused("admin second factor", "admin_two_factor_required"));
        }
    }
    Ok(Some(who))
}

/// Whom a route is asked to be for. One of connected sources asks a signed-in user and no more: its function says they
/// are off
fn level(route: &Route) -> Gate {
    if route.connected {
        Gate::User
    } else {
        route.gate
    }
}

/// The role a route asks on its profile, of who is signed in; a refusal is logged
fn role_asked(
    app: &App,
    others: &dyn Others,
    req: &Req,
    user: Option<UserId>,
    profile: ProfileId,
    need: Role,
) -> Result<(), Fail> {
    // a route that asks a role of no one signed in lets no one in
    let user = user.ok_or_else(|| fail(401, NOT_SIGNED_IN, Some("not_signed_in")))?;
    on_profile(app, user, profile, need).map_err(|(refused, what)| {
        if let Some(what) = what {
            others.note(app, req, what);
        }
        refused
    })
}

/// The whole question asked again, of a request that has waited or is to be answered with an earlier answer: the
/// session and its account, the route's gate, then its role
fn asked_again(
    app: &App,
    others: &dyn Others,
    req: &Req,
    mode: Mode,
    route: &Route,
    profile: Option<ProfileId>,
) -> Result<Option<Sign>, Fail> {
    let who = gate(app, others, req, mode, level(route))?;
    if let (Some(need), Some(profile)) = (route.role, profile) {
        let user = who.as_ref().map(|who| who.signed.user);
        role_asked(app, others, req, user, profile, need)?;
    }
    Ok(who)
}

/// The number of the profile a route's role is asked on; None where none is asked
fn profile_of(
    others: &dyn Others,
    req: &Req,
    route: &Route,
    ids: &Ids,
    sent: &Value,
) -> Result<Option<ProfileId>, Fail> {
    let written = |text: Option<&str>| match text {
        None => Ok(None),
        // one past any number a row has is no row
        Some(text) => others
            .number(text)
            .map(|n| Some(ProfileId(n)))
            .ok_or_else(|| fail(404, "Not found.", None)),
    };
    // one that has to be named and isn't is not let past the role
    let unnamed = || fail(404, "Not found.", None);
    let queried = |name: &str| {
        let mut sent = req.query.0.iter().rev();
        written(sent.find(|(held, _)| held == name).map(|(_, v)| v.as_str()))
    };
    match route.of {
        Of::Nothing | Of::Route => Ok(None),
        Of::Path => written(ids.get("pid")),
        Of::Query(name) => queried(name)?.map(Some).ok_or_else(unnamed),
        Of::MaybeQuery(name) => queried(name),
        Of::Sent(name) => match sent {
            Value::Object(fields) => match fields.get(name) {
                Some(Value::Int(Int::Small(n))) => Ok(Some(ProfileId(*n))),
                _ => Err(unnamed()),
            },
            _ => Err(unnamed()),
        },
    }
}

/// What is asked of every request, in its order. A page outside `/api/` passes with no route
pub fn pass(
    app: &App,
    others: &dyn Others,
    req: &Req,
    body: &mut dyn Incoming,
) -> Result<Passed, Reply> {
    let api = req.path.starts_with("/api/");
    let headed = |reply| if api { api_headers(reply) } else { reply };
    let mode = modes::of(req.listener, others.demo(), app.freeze.frozen().is_some());
    if mode == Mode::Unknown {
        return Err(headed(not_found(mode)));
    }
    let (methods, most) = rule(&req.path);
    body.cap(most);
    let found = if api {
        find(req.method, &req.path)
    } else {
        None
    };
    let route = found.as_ref().map(|(route, _)| *route);
    let verdict = modes::verdict(mode, route);
    let too_long = header(req, CONTENT_LENGTH.as_str())
        .parse::<u64>()
        .is_ok_and(|length| length > most);
    let takes = methods.is_none_or(|methods| methods.contains(&req.method));
    // the sharing port looks at the address and at what it serves before the sizes
    if mode != Mode::Sharing {
        if req.listener == Listener::Https && !takes {
            return Err(refused_at_the_door(405, "That method isn't allowed here."));
        }
        if too_long {
            return Err(refused_at_the_door(413, TOO_MUCH));
        }
    }
    if let Some(name) = foreign_name(app, others, req) {
        // from the internet any name comes to the sharing port, which has no session to guard
        if mode != Mode::Sharing {
            others.note(app, req, Noted::Host(&cut(&name), &cut(&req.path)));
        }
        return Err(said(&fail(400, HOST_REFUSED, None)));
    }
    if mode == Mode::Sharing {
        let robots = req.path == "/robots.txt" && matches!(req.method, M::Get | M::Head);
        let page = matches!(req.method, M::Get | M::Head) && modes::serves(mode, &req.path);
        let allowed = api && verdict == Verdict::Allow && {
            // a profile's number that no profile could have is no address here
            let pid = found.as_ref().and_then(|(_, ids)| ids.get("pid"));
            pid.is_none_or(|p| p.len() <= 18 && p.bytes().all(|b| b.is_ascii_digit()))
        };
        if !(robots || page || allowed) {
            return Err(headed(not_found(mode)));
        }
        if too_long {
            return Err(refused_at_the_door(413, TOO_MUCH));
        }
    }
    let preview = mode == Mode::Demo && verdict == Verdict::Preview;
    let mut refused = if api {
        turned_away(app, mode, verdict)
    } else if mode != Mode::Sharing && !modes::serves(mode, &req.path) {
        Some(not_found(mode))
    } else {
        None
    };
    // the count replaces a refusal: the address is over it either way
    if mode == Mode::Demo
        && api
        && let Some(wait) = others.count(req.ip, preview)
    {
        refused = Some(said(&Fail {
            retry: Some(wait),
            ..fail(
                429,
                "The demo is busy for this address. Try again in a minute.",
                Some("demo_busy"),
            )
        }));
    }
    let change = api && !matches!(req.method, M::Get | M::Head | M::Options);
    if refused.is_none() && change {
        let origin = header(req, "origin");
        let ours = header(req, "x-sanguity") == "1"
            && (origin.is_empty() || same_site(app, others, req, &origin));
        if !ours {
            if mode != Mode::Sharing {
                others.note(app, req, Noted::CrossSite(&cut(&origin)));
            }
            return Err(said(&fail(403, CROSS_SITE, None)));
        }
    }
    let json = route.is_some_and(|route| route.body == Body::Json);
    let mut bytes = None;
    if refused.is_none() && change && (most == WHOLE || json) {
        match read_whole(body) {
            Ok(read) if too_deep(&read) => refused = Some(said(&fail(400, TOO_DEEP, None))),
            Ok(read) => bytes = Some(read),
            Err(reply) => refused = Some(reply),
        }
    }
    let mut admitted = None;
    if refused.is_none() && change {
        let exempt = matches!(mode, Mode::Updating | Mode::Sharing);
        admitted = app.freeze.admit(SAVING, exempt);
        if admitted.is_none() {
            refused = Some(updating(app));
        }
    }
    if let Some(reply) = refused {
        return Err(headed(reply));
    }
    let mut passed = Passed {
        route: None,
        ids: Ids::default(),
        who: None,
        profile: None,
        sent: Value::Null,
        let_in: Let::default(),
        mode,
        preview,
        admitted,
    };
    if !api {
        return Ok(passed);
    }
    let Some((route, ids)) = found else {
        return Err(api_headers(lost(others, req)));
    };
    let asked = |passed: &mut Passed| -> Result<(), Fail> {
        let mut came = Came::Nothing;
        // what can't be read is said before anything about the session
        if let Some(read) = bytes.filter(|_| json)
            && !read.is_empty()
        {
            let kind = req.headers.get(CONTENT_TYPE).map(HeaderValue::as_bytes);
            came = others.came(kind, &read)?;
        }
        let level = level(route);
        passed.who = gate(app, others, req, mode, level)?;
        passed.let_in.user = passed.who.as_ref().map(|who| who.signed.user);
        passed.let_in.admin = level == Gate::Admin;
        if route.connected {
            return Ok(());
        }
        passed.sent = others.ask(route, &ids, &req.query, came)?;
        let Some(need) = route.role else {
            return Ok(());
        };
        let Some(profile) = profile_of(others, req, route, &ids, &passed.sent)? else {
            return Ok(());
        };
        role_asked(app, others, req, passed.let_in.user, profile, need)?;
        passed.profile = Some(profile);
        passed.let_in.roles.push((profile, need));
        Ok(())
    };
    asked(&mut passed).map_err(|refused| api_headers(said(&refused)))?;
    passed.route = Some(route);
    passed.ids = ids;
    Ok(passed)
}

/// `now` in seconds
fn seconds(app: &App) -> i64 {
    let now = (app.now)();
    let utc = now.to_utc().unwrap_or(now);
    utc.date.ordinal() * 86_400
        + i64::from(utc.hour) * 3600
        + i64::from(utc.minute) * 60
        + i64::from(utc.second)
}

/// Runs the route of a request that passed. A create already answered is answered as before, and not run; one that
/// waited for another, or is to be given an earlier answer, is first asked the whole question again
pub fn carry(
    app: &App,
    others: &dyn Others,
    req: &Req,
    body: &mut dyn Incoming,
    mut passed: Passed,
) -> Reply {
    let Some(route) = passed.route else {
        return said(&fail(404, "Not Found", None));
    };
    // no one is signed in on the sharing port, and the demo's visitors share one sign-in: nothing is remembered there
    let once = passed.who.as_ref().filter(|_| passed.mode != Mode::Demo);
    let once = once.and_then(|who| {
        let user = who.signed.user;
        Key::of(req, user, &who.token).map(|key| (key, user))
    });
    let mut ticket = None;
    if let Some((key, user)) = once {
        let began = app.once.begin(key, seconds(app), &Now { app, user });
        let again = match &began {
            Begin::Run(run) => run.waited(),
            Begin::Repeat(_) | Begin::AsSent => true,
            Begin::Busy => false,
        };
        if again {
            match asked_again(app, others, req, passed.mode, route, passed.profile) {
                Ok(who) => passed.who = who,
                Err(refused) => return api_headers(said(&refused)),
            }
        }
        match began {
            Begin::Run(run) => ticket = Some(run),
            Begin::Repeat(reply) => return api_headers(reply),
            Begin::AsSent => {}
            Begin::Busy => {
                return api_headers(said(&Fail {
                    retry: Some(2),
                    ..fail(503, "The server is busy. Try again in a moment.", None)
                }));
            }
        }
    }
    let who = passed.who.as_ref().map(|who| who.signed.clone());
    let holds = who.clone();
    let let_in = LetIn::new(passed.let_in);
    let log = Ended::default();
    let still = |read: &Read<'_>| match (&holds, let_in.asks()) {
        (Some(who), Some(asked)) => still_under_lock(others, who, &asked, read, &log),
        // the route has ended its own access
        (Some(_), None) => Ok(()),
        (None, _) => Err(Denied::SignedOut.into()),
    };
    let still: &Still<'_> = &still;
    let mut ask = Ask::new(req, passed.ids, Some(body));
    ask.who = who;
    ask.still = Some(still);
    ask.sent = passed.sent;
    ask.profile = passed.profile;
    ask.let_in = let_in.clone();
    let reply = (route.run)(app, &mut ask).unwrap_or_else(|refused| said(&refused));
    let unasked = route.of == Of::Route && reply.status < 300 && !let_in.asked_a_role();
    let unasked = unasked.then_some(Noted::Unasked(route.at.1));
    let under_lock = std::mem::take(&mut *log.lock().unwrap_or_else(PoisonError::into_inner));
    for what in ask.noted.into_iter().chain(under_lock).chain(unasked) {
        others.note(app, req, what);
    }
    let reply = api_headers(reply);
    if let Some(ticket) = ticket {
        ticket.keep(&reply, let_in.now(), seconds(app));
    }
    reply
}

/// A request's whole way: what is asked of it, then its route
pub fn answer(app: &App, others: &dyn Others, req: &Req, body: &mut dyn Incoming) -> Reply {
    match pass(app, others, req, body) {
        Ok(passed) => carry(app, others, req, body, passed),
        Err(reply) => reply,
    }
}

#[cfg(test)]
#[path = "../../tests/unit/guard.rs"]
mod tests;
