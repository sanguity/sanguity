//! An upload at the door: who sent it, how much, and in what order it is asked

use std::borrow::Cow;
use std::io::{self, Read};
use std::net::IpAddr;

use aws_lc_rs::hmac;
use http::header::{AUTHORIZATION, CONNECTION, CONTENT_LENGTH, CONTENT_TYPE, RETRY_AFTER};
use http::{HeaderMap, HeaderName, HeaderValue};
use pycompat::json::{self, Kind, Options, Read as Document, Style, Value};
use pycompat::text::{lower, strip};
use store::watchdb::tables::Slot;
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

use crate::http::conn::{BodyReader, Ended};
use crate::http::reply::{Reply, Sent as Out};
use crate::http::req::{M, Req};
use crate::receiver::{Kept, Keys, Secret, Sent, Shared, Unread, held, shared_secret};
use crate::signin::throttle::{upload_secret, upload_signature};
use crate::table::shape::{decoded, levels, shortened};

/// The most an upload may be
const MAX_BODY: u64 = 32 * 1024 * 1024;
/// The room a disk keeps before an upload is taken: more than 4 times the most an upload may be
const MIN_FREE: u64 = 256 * 1024 * 1024;
/// The most an upload's reading may be estimated to take
const PARSE_MEMORY: u64 = 768 * 1024 * 1024;
/// How many arrays and objects may lie inside each other
const DEEPEST: usize = 64;
/// The largest whole number a signed upload holds as a whole number
const WHOLE_MOST: u64 = (1 << 53) - 1;

const BUSY: &str = "Too many uploads are being checked at once. Try again in a minute.";
const FULL: &str = "The server's disk is nearly full, so the upload was not kept. It will be taken once there is room.";
const TOO_BIG: &str = "The upload would take more of the server's memory to read than health data does, so it was not read.";
const SLOW: &str =
    "The upload came in too slowly, so it was stopped. Try again on a better connection.";

const SIGNATURE: HeaderName = HeaderName::from_static("x-signature");

/// An answer in plain text, after which the connection is closed; `wait`: seconds before another try, 0 for none
fn answer(status: u16, wait: u64, message: &'static str) -> Reply {
    let mut headers = HeaderMap::new();
    if wait > 0 {
        headers.insert(RETRY_AFTER, HeaderValue::from(wait));
    }
    headers.insert(CONTENT_TYPE, HeaderValue::from_static("text/plain"));
    if status != 204 {
        headers.insert(CONTENT_LENGTH, HeaderValue::from(message.len()));
    }
    headers.insert(CONNECTION, HeaderValue::from_static("close"));
    Reply {
        status,
        headers,
        out: Out::Bytes(message.as_bytes().into()),
    }
}

/// A header's first value as the Python receiver has it, a byte a character, without the space around it
fn header(headers: &HeaderMap, name: HeaderName) -> String {
    let text: String = headers
        .get(name)
        .map_or(&[][..], HeaderValue::as_bytes)
        .iter()
        .map(|&byte| char::from(byte))
        .collect();
    strip(&text).to_owned()
}

/// The secret of `Authorization: Bearer <secret>`, empty where it says no such thing
fn bearer(authorization: &str) -> Zeroizing<String> {
    let mut start = authorization.chars();
    let word: String = start.by_ref().take(7).collect();
    let token = if lower(&word) == "bearer " {
        strip(start.as_str())
    } else {
        ""
    };
    Zeroizing::new(token.to_owned())
}

/// Who a secret's uploads are, as they are taken now
struct Taking<'a> {
    secrets: Vec<(&'a str, &'a [u8])>,
}

impl Taking<'_> {
    /// The first secret `right` says made it, with whose it is. Every one is asked, whichever it is
    fn whose(&self, right: impl Fn(&[u8]) -> bool) -> Option<Secret> {
        let mut found = None;
        for (slot, secret) in &self.secrets {
            if right(secret) && found.is_none() {
                found = Some(Secret {
                    slot: (*slot).to_owned(),
                    text: Zeroizing::new(secret.to_vec()),
                });
            }
        }
        found
    }

    /// Whether that slot still has that secret. Every one is compared, whichever it is
    fn holds(&self, matched: &Secret) -> bool {
        self.secrets.iter().fold(false, |found, (slot, secret)| {
            let same = bool::from(secret.ct_eq(&matched.text));
            found | (same && *slot == matched.slot)
        })
    }
}

impl Shared {
    /// Gives `asked` the secrets taken now: every profile's, then the install's single one while that is in use. A
    /// secrets file that can't be read, with nothing read of it before, takes nothing: never the single secret in its
    /// place
    fn taking<T>(&self, asked: impl FnOnce(&Taking<'_>) -> T) -> Result<T, Unread> {
        let keys = match self.keys() {
            Ok(keys) => keys,
            Err(_) => {
                return Ok(asked(&Taking {
                    secrets: Vec::new(),
                }));
            }
        };
        let keys: Option<&Keys> = keys.as_deref();
        let shared = match keys.is_none_or(|keys| keys.legacy) {
            true => shared_secret(&self.parts.files.shared)?,
            false => None,
        };
        let mut secrets: Vec<(&str, &[u8])> = keys
            .iter()
            .flat_map(|keys| &keys.profiles)
            .map(|secret| (secret.slot.as_str(), secret.text.as_slice()))
            .collect();
        if let Some(shared) = &shared {
            secrets.push(("", shared.as_slice()));
        }
        Ok(asked(&Taking { secrets }))
    }

    fn tracking(&self, slot: &str) -> bool {
        // a file that can't be read has turned nothing on
        match self.keys() {
            Ok(Some(keys)) => keys.cycle.iter().any(|on| on == slot),
            Ok(None) | Err(_) => false,
        }
    }

    fn say(&self, line: &str, who: IpAddr) {
        (self.parts.say)(&format!("{line} {who}"));
    }

    /// A secret that can't be read ends the request, and counts against nobody
    fn unread(&self, unread: Unread) -> Reply {
        (self.parts.say)(&format!("FAILED to read the shared secret ({unread})"));
        answer(500, 0, "")
    }
}

/// A place among the unchecked reads, given back when dropped
struct Unchecked<'a>(&'a Shared);

impl Drop for Unchecked<'_> {
    fn drop(&mut self) {
        let mut reading = held(&self.0.reading);
        reading.unchecked = reading.unchecked.saturating_sub(1);
    }
}

/// A place among the checked reads, given back when dropped
struct Checked<'a>(&'a Shared, String);

impl Drop for Checked<'_> {
    fn drop(&mut self) {
        let mut reading = held(&self.0.reading);
        if let Some(count) = reading.checked.get_mut(&self.1) {
            *count -= 1;
            if *count == 0 {
                reading.checked.remove(&self.1);
            }
        }
    }
}

impl Shared {
    fn unchecked_is_free(&self) -> bool {
        held(&self.reading).unchecked < self.parts.places.unchecked
    }

    fn unchecked(&self) -> Option<Unchecked<'_>> {
        let mut reading = held(&self.reading);
        if reading.unchecked >= self.parts.places.unchecked {
            return None;
        }
        reading.unchecked += 1;
        drop(reading);
        Some(Unchecked(self))
    }

    fn checked(&self, slot: &str) -> Option<Checked<'_>> {
        let places = self.parts.places;
        let mut reading = held(&self.reading);
        let all: usize = reading.checked.values().sum();
        let its = reading.checked.get(slot).copied().unwrap_or_default();
        if its >= places.a_profile || all >= places.checked {
            return None;
        }
        reading.checked.insert(slot.to_owned(), its + 1);
        drop(reading);
        Some(Checked(self, slot.to_owned()))
    }
}

/// The first of a body that has arrived: the call waits for it
fn first_of(body: &mut BodyReader, length: usize) -> io::Result<Vec<u8>> {
    let mut first = vec![0; length.min(64 * 1024)];
    let read = body.read(&mut first)?;
    first.truncate(read);
    Ok(first)
}

/// The rest after `first`, to the `length` the client said; an error where it didn't all come
fn all_of(body: &mut BodyReader, mut first: Vec<u8>, length: usize) -> io::Result<Vec<u8>> {
    first.reserve_exact(length.saturating_sub(first.len()));
    body.read_to_end(&mut first)?;
    if first.len() < length {
        return Err(io::ErrorKind::UnexpectedEof.into());
    }
    Ok(first)
}

/// Takes one request of the receiver's. The connection closes after every answer
pub fn intake(shared: &Shared, req: Req, body: &mut BodyReader) -> Reply {
    // as Python's server reads a path that starts with more than one slash
    let path = match req.path.starts_with("//") {
        true => Cow::Owned(format!("/{}", req.path.trim_start_matches('/'))),
        false => Cow::Borrowed(req.path.as_str()),
    };
    match req.method {
        M::Get if path == "/healthz" && req.query.0.is_empty() => answer(204, 0, ""),
        M::Get => answer(404, 0, ""),
        M::Post if matches!(path.as_ref(), "/ingest" | "/ingest/") => upload(shared, &req, body),
        M::Post => answer(404, 0, ""),
        _ => answer(501, 0, ""),
    }
}

fn upload(shared: &Shared, req: &Req, body: &mut BodyReader) -> Reply {
    let given = header(&req.headers, SIGNATURE);
    let token = bearer(&header(&req.headers, AUTHORIZATION));
    let who = req.ip;
    if given.is_empty() && token.is_empty() {
        shared.say("rejected: neither signed nor a secret, from", who);
        return answer(401, 0, "");
    }
    let length = match req.headers.get(CONTENT_LENGTH).map(HeaderValue::as_bytes) {
        Some(digits) if !digits.is_empty() && digits.iter().all(u8::is_ascii_digit) => {
            // digits past a u64 are past the most too
            std::str::from_utf8(digits)
                .ok()
                .and_then(|text| text.parse().ok())
                .unwrap_or(u64::MAX)
        }
        _ => 0,
    };
    if length == 0 || length > MAX_BODY {
        return answer(if length > MAX_BODY { 413 } else { 400 }, 0, "");
    }
    let Ok(size) = usize::try_from(length) else {
        return answer(413, 0, "");
    };
    body.cap(MAX_BODY);
    body.answer_if_slow();

    let mut matched = None;
    let mut read = None;
    if !token.is_empty() {
        let right = |secret: &[u8]| bool::from(secret.ct_eq(token.as_bytes()));
        matched = match shared.taking(|taking| taking.whose(right)) {
            Ok(matched) => matched,
            Err(unread) => return shared.unread(unread),
        };
    }
    if matched.is_none() && !given.is_empty() {
        let tries = upload_signature(who);
        let wait = shared.throttle.wait(&tries, (shared.parts.now)());
        if wait > 0 {
            return answer(429, wait, "");
        }
        let busy = || {
            shared.say("refused: too many uploads being checked at once, from", who);
            answer(503, 30, BUSY)
        };
        if !shared.unchecked_is_free() {
            return busy();
        }
        // a place is taken once some of the body is here: a sender of none holds no place
        let arrived = match first_of(body, size) {
            Ok(first) => {
                let Some(place) = shared.unchecked() else {
                    return busy();
                };
                // the address may have been made to wait while this body was on its way
                let wait = shared.throttle.wait(&tries, (shared.parts.now)());
                if wait > 0 {
                    return answer(429, wait, "");
                }
                let arrived = all_of(body, first, size);
                drop(place);
                arrived
            }
            Err(error) => Err(error),
        };
        // a body that never arrives whole is a bad try too
        let arrived = match arrived {
            Ok(arrived) => arrived,
            Err(_) => {
                shared.throttle.fail(&tries, (shared.parts.now)());
                return cut_short(shared, body, who);
            }
        };
        let right = |secret: &[u8]| {
            let key = hmac::Key::new(hmac::HMAC_SHA256, secret);
            let tag = hmac::sign(&key, &arrived);
            let mut expected = String::from("sha256=");
            for byte in tag.as_ref() {
                expected.push_str(&format!("{byte:02x}"));
            }
            bool::from(expected.as_bytes().ct_eq(given.as_bytes()))
        };
        matched = match shared.taking(|taking| taking.whose(right)) {
            Ok(matched) => matched,
            Err(unread) => return shared.unread(unread),
        };
        read = Some(arrived);
    }
    let Some(matched) = matched else {
        if given.is_empty() {
            let tries = upload_secret(who);
            let now = (shared.parts.now)();
            shared.throttle.fail(&tries, now);
            shared.say("rejected: wrong secret from", who);
            let wait = shared.throttle.wait(&tries, now);
            return answer(if wait > 0 { 429 } else { 401 }, wait, "");
        }
        shared
            .throttle
            .fail(&upload_signature(who), (shared.parts.now)());
        shared.say("rejected: bad signature from", who);
        return answer(401, 0, "");
    };
    let Some(_place) = shared.checked(&matched.slot) else {
        shared.say("refused: too many uploads being read at once, from", who);
        return answer(503, 30, BUSY);
    };

    match (shared.parts.free)() {
        Ok(free) if free >= MIN_FREE => {}
        Ok(_) => {
            shared.say("refused: the disk is nearly full, from", who);
            return answer(503, 900, FULL);
        }
        Err(error) => {
            let line = format!("FAILED to ask the disk's room ({:?}), from", error.kind());
            shared.say(&line, who);
            return answer(500, 0, "");
        }
    }
    let read = match read {
        Some(read) => read,
        None => match first_of(body, size).and_then(|first| all_of(body, first, size)) {
            Ok(read) => read,
            Err(_) if body.ended() == Some(Ended::TooSlow) => {
                shared.say("refused: an upload came in too slowly, from", who);
                return answer(408, 0, SLOW);
            }
            // gone before its body was all here
            Err(_) => return answer(400, 0, ""),
        },
    };
    keep(shared, &matched, &given, read, who)
}

/// The answer to a signed body that didn't all arrive
fn cut_short(shared: &Shared, body: &BodyReader, who: IpAddr) -> Reply {
    if body.ended() == Some(Ended::TooSlow) {
        shared.say("refused: an upload came in too slowly, from", who);
        return answer(408, 0, SLOW);
    }
    shared.say(
        "rejected: an upload ended before its body was all sent, from",
        who,
    );
    answer(400, 0, "")
}

/// An upload whose secret is right: read over, its cycle records left out, and kept
fn keep(shared: &Shared, matched: &Secret, given: &str, read: Vec<u8>, who: IpAddr) -> Reply {
    let sent = match given.is_empty() {
        true => Sent::Bearer,
        false => Sent::Signed,
    };
    if records::read::json::cost(&read) > PARSE_MEMORY {
        shared.say("refused: an upload too large to read, from", who);
        return answer(413, 0, TOO_BIG);
    }
    if let Some(why) = refusal(&read, sent) {
        shared.say(&format!("refused: an upload {why}, from"), who);
        return answer(400, 0, "");
    }
    // cycle records left out unless this profile turned tracking on, before anything is kept
    let Some(left) = left_out(&read, shared.tracking(&matched.slot)) else {
        return answer(400, 0, "");
    };
    let slot = Slot(matched.slot.clone());
    let waiting = match shared.parts.keeps.keep(&slot, &left, sent) {
        Kept::Had => return answer(200, 0, "ok"),
        Kept::New(waiting) => waiting,
        Kept::Busy => {
            shared.say("refused: the same upload is still being kept, from", who);
            return answer(503, 30, BUSY);
        }
        Kept::Failed => {
            shared.say("FAILED to keep an upload, from", who);
            return answer(500, 0, "");
        }
    };
    // its secret may have gone while it was checked and written
    match shared.taking(|taking| taking.holds(matched)) {
        Ok(true) => {
            waiting.fold_in();
            answer(200, 0, "ok")
        }
        Ok(false) => {
            waiting.take_back();
            shared.say(
                "rejected: the secret went before the upload was kept, from",
                who,
            );
            answer(401, 0, "")
        }
        Err(unread) => {
            waiting.take_back();
            shared.unread(unread)
        }
    }
}

const OPTIONS: Options = Options {
    max_depth: 2 * DEEPEST,
    keep_decimals: false,
};

/// An upload's text read as Python's `json.loads` reads it
fn document(text: &str) -> Option<Document> {
    match json::read(text, &OPTIONS) {
        Err(error) if error.kind == Kind::LongNumber => {
            json::read(&shortened(text), &OPTIONS).ok() // weakened: no document, which is refused
        }
        read => read.ok(), // weakened: no document, which is refused
    }
}

/// Why an upload whose secret is right is refused before anything of it is kept, or None. Nested past 64 levels or not
/// a JSON object, either way of sending; a signed one read as the Life Dashboard Protocol reads it, and of its 1.x
fn refusal(body: &[u8], sent: Sent) -> Option<&'static str> {
    const NOT_OBJECT: &str = "nested past 64 levels, or that isn't a JSON object";
    const NOT_STRICT: &str = "that isn't JSON as the Life Dashboard Protocol reads it";
    if sent == Sent::Bearer {
        let text = decoded(body, char::REPLACEMENT_CHARACTER).map(|text| text.text);
        let object = text.is_some_and(|text| {
            levels(&text) <= DEEPEST
                && text
                    .trim_start_matches([' ', '\t', '\n', '\r'])
                    .starts_with('{')
        });
        return (!object).then_some(NOT_OBJECT);
    }
    let Ok(text) = std::str::from_utf8(body) else {
        return Some(NOT_STRICT);
    };
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    if levels(text) > DEEPEST {
        return Some(NOT_STRICT);
    }
    let Some(read) = document(text) else {
        return Some(NOT_STRICT);
    };
    // half a surrogate pair, or a name twice in one object
    if read.mended || read.repeated || !finite(&read.value) {
        return Some(NOT_STRICT);
    }
    let Value::Object(upload) = read.value else {
        return Some(NOT_STRICT);
    };
    match upload.get("protocol") {
        None | Some(Value::Null) => None,
        Some(Value::Str(version)) if version.split('.').next() == Some("1") => None,
        Some(_) => Some("of another major version of the Life Dashboard Protocol"),
    }
}

/// Whether every number is one a double holds
fn finite(value: &Value) -> bool {
    match value {
        Value::Float(x) | Value::Decimal(x, _) => x.is_finite(),
        Value::Int(whole) => {
            matches!(whole, json::Int::Small(n) if n.unsigned_abs() <= WHOLE_MOST)
                || whole.to_f64().is_some()
        }
        Value::Array(items) => items.iter().all(finite),
        Value::Object(object) => object.values().all(finite),
        Value::Null | Value::Bool(_) | Value::Str(_) => true,
    }
}

/// An upload's bytes as they may be kept: as they came where there is nothing to take out, else written again without
/// it; None where they aren't JSON
fn left_out(body: &[u8], tracking: bool) -> Option<Cow<'_, [u8]>> {
    let text = decoded(body, char::REPLACEMENT_CHARACTER)?.text;
    let mut read = document(&text)?;
    let taken = records::watch::cycle::strip(&mut read.value, tracking);
    // of a name there twice the bytes hold both, and the value that was looked through only the last
    if taken == 0 && !read.repeated {
        return Some(Cow::Borrowed(body));
    }
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    Some(Cow::Owned(json::write(&read.value, style).into_bytes()))
}
