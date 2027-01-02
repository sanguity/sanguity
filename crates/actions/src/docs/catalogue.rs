//! Each document's entry in the catalogue (0.4.2's `doccat.py` and `keydocs.py`, and their routes): its title, date,
//! Kind, tags and the rest, changed one document at a time or many at once, the key documents, the list of documents,
//! several of them as one zip, and what an own export brings back

mod back;
mod zip;

use std::collections::{HashMap, HashSet};
use std::fmt::{self, Write as _};
use std::ops::Deref;

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Style, Value, truthy, write};
use pycompat::text::{decimal, first, strip};
use records::Edition;
use records::assemble::Mode;
use records::base::identity::{key_of, marked_keys};
use records::base::kinds;
use records::base::links::document_of;
use records::base::names::IDENT;
use records::docs::catalogue::{self as entry, DOC_KINDS, KEY_DOCS_MOST, NOTE_MOST};
use records::docs::change;
use records::docs::list::{self as listing_of, Listing, Reads};
use records::error::{LogicError, Refusal};
use records::keys::marks::{edit_target, rows_held};
use records::snapshot::ctx::{Attached as _, FileRef};
use records::snapshot::records::Event;
use records::snapshot::rows::Rows;
use records::snapshot::unread::Unread;
use records::write::zlib;
use store::activity::Action;
use store::rows::documents::{self as rows_of, Keep};
use store::rows::entries::{doc_catalog, doc_links, doc_tags};
use store::rows::people::{Role, profiles};
use store::rows::records::{edits, events};
use store::rows::{ProfileId, UserId};
use store::sealed::{Body, Kept, Sealed};
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;
use vault::password::{Pepper, same};

use super::links;
use crate::call::{By, Call};
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, DocId, Done, Kind, Rev, Said};
use crate::gate::{self, Need};
use crate::settings;

pub(crate) use back::{Brought, Load, Tags, load_back, tags_back};
pub use zip::{Packed, ZIP_FILES_MOST, ZIP_MOST, Zip, zip, zip_names};

/// The most documents of one change
pub const BULK_MOST: usize = 500;
/// The longest undo of a change that is offered, in characters: a request takes no more
pub const UNDO_MOST: usize = 48_000;
/// The most an undo's rows come to unpacked, in bytes
const UNPACKED_MOST: usize = 64 << 20;
const TITLE_MOST: usize = 300;

/// What undoes a change, as it is sent: whoever holds it can undo the change, so nothing that prints it shows it
#[derive(Clone, PartialEq, Eq)]
pub struct Undo(pub String);

impl Deref for Undo {
    type Target = str;

    fn deref(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Undo {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Undo")
    }
}

pub(crate) const NO_SUCH: &str = "There's no such document in this profile's records.";
const CHANGED: &str = "Someone changed this document since you opened it.";
const FORGED: &str = "That Undo isn't the one this change gave, so nothing was changed.";
const TOO_MANY_KEYS: &str = "At most 100 key documents.";
const NOT_MARKED: &str = "That document isn't marked as a key document.";
const NO_MARK: &str = "Only a document, a letter or a report can be a key document.";

/// What an undo is signed for: never to be changed, the NUL at the end included, as what one gave is taken by the other
const CHANGE: &[u8] = b"sanguity documents undo\0";
pub(super) const TAG: &[u8] = b"sanguity tag undo\0";

pub(super) fn said(kind: Kind, words: &'static str) -> ActionError {
    Said::new(kind, words).into()
}

pub(super) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

pub(super) fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn counted(n: usize) -> i64 {
    i64::try_from(n).unwrap_or(i64::MAX)
}

/// A refusal of the catalogue's in its words
pub(super) fn refusal(error: LogicError) -> ActionError {
    match error {
        LogicError::Refused(Refusal(words)) => said(Kind::Wrong, words),
        other => other.into(),
    }
}

/// An editor's act. Who may not is told before the write lock is waited for, and again under it
pub(super) fn act<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<Done<T>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), f)?;
    if done.changed {
        d.forget(p);
    }
    Ok(done)
}

/// The line of a change to the documents: a count, and nothing of what it was
pub(super) fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
    count: usize,
    also: Option<&str>,
) -> Result<(), ActionError> {
    let mut detail = Object::new();
    detail.insert("change", text(change));
    detail.insert("count", int(counted(count)));
    if let Some(also) = also {
        detail.insert(also.to_owned(), Value::Bool(true));
    }
    gate::log(d, w, c, Some(p), Action::Documents, &Value::Object(detail))
}

pub(super) fn user(c: &Call<'_>) -> Option<UserId> {
    match c.by {
        By::Person { user, .. } => Some(user),
        By::Program(_) | By::Removed { .. } => None,
    }
}

/// What a sealed value holds; `Unreadable` where that can't be told, and then nothing is written over it
pub(super) fn read<T: Body>(r: &Read<'_>, sealed: &Sealed<T>) -> Result<T, ActionError> {
    r.open(sealed).map_err(|_| ActionError::Unreadable)
}

pub(super) fn object(r: &Read<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    match read(r, sealed)? {
        Kept(Value::Object(map)) => Ok(map),
        Kept(_) => Err(ActionError::Unreadable),
    }
}

/// The hash a document's entry and links are found by
pub(super) fn key_hash(keys: &SourceKeys, key: &str) -> Result<String, ActionError> {
    keys.search(key).ok_or_else(|| said(Kind::Gone, NO_SUCH))
}

pub(super) fn keys(d: &Desk, c: &Call<'_>) -> SourceKeys {
    SourceKeys::from(d.ctx(c).pepper)
}

/// A row of the catalogue
pub(super) struct Row {
    pub id: i64,
    pub hash: String,
    pub body: Object,
}

/// The profile's rows, each read: where one can't be, so much can't be told
pub(super) fn rows(r: &Read<'_>, p: ProfileId) -> Result<Vec<Row>, ActionError> {
    doc_catalog::of_profile(r, p)?
        .map(|row| {
            let row = row?;
            Ok(Row {
                id: row.id,
                body: object(r, &row.body)?,
                hash: row.key_hash,
            })
        })
        .collect()
}

/// The body of the document's row, by its key; none where it has none
pub(super) fn body(r: &Read<'_>, p: ProfileId, hash: &str) -> Result<Option<Object>, ActionError> {
    let row = rows_of::kept(r, p, hash)?;
    row.map(|row| object(r, &row.body)).transpose()
}

/// The numbers of the profile's tags
pub(super) fn known(r: &Read<'_>, p: ProfileId) -> Result<HashSet<i64>, ActionError> {
    let tags = doc_tags::of_profile(r, p)?;
    Ok(tags
        .map(|tag| tag.map(|tag| tag.id))
        .collect::<Result<_, _>>()?)
}

/// Keeps `body` as the document's row, by nobody where `by` is none; one that says nothing has no row. Its number
pub(super) fn put(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (hash, key): (&str, &str),
    body: Object,
    by: Option<UserId>,
) -> Result<Option<i64>, ActionError> {
    let id = if body.is_empty() {
        if let Some(row) = rows_of::kept(w, p, hash)? {
            doc_catalog::delete(w, p, row.id)?;
        }
        None
    } else {
        let row = Keep {
            key_hash: hash,
            key,
            body: &Kept(Value::Object(body)),
            by,
            at: c.seconds(),
        };
        Some(rows_of::keep(w, p, &row)?)
    };
    w.bump(p)?;
    Ok(id)
}

/// A row's body alone written again: who changed the document, and when, stay
pub(super) fn rewrite(
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    body: Object,
) -> Result<(), ActionError> {
    let body = Kept(Value::Object(body));
    doc_catalog::update(w, p, id, &[doc_catalog::Change::Body(&body)])?;
    Ok(())
}

/// How many of the records' events, and of what they hold, couldn't be read
fn left_out(rows: &Rows) -> u64 {
    let of = |column| rows.unread.of("events", column);
    of("body").saturating_add(of("detail"))
}

/// The records as the write finds them; none where there are none. A document is kept under its first record's key, so
/// with a record that can't be read there is no telling whose row is whose, and nothing is written
pub(super) fn whole(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Option<Opened>, ActionError> {
    let opened = d.within(w, c, p, Mode::Shown)?;
    match &opened {
        Some(opened) if left_out(&opened.rows) > 0 => Err(ActionError::Unreadable),
        _ => Ok(opened),
    }
}

/// The profile's records as the write finds them, with what the documents are kept under
pub(super) fn shown(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Opened, ActionError> {
    let opened = whole(d, w, c, p)?;
    opened.ok_or_else(|| said(Kind::Gone, NO_SUCH))
}

/// The key the document's row and links are kept under: its first record's, hidden or merged away or not
pub(super) fn row_key<'a>(opened: &'a Opened, doc: &str) -> Result<&'a str, ActionError> {
    let key = opened.records.filed().keys.get(doc);
    key.map(String::as_str)
        .filter(|key| !key.is_empty())
        .ok_or_else(|| said(Kind::Gone, NO_SUCH))
}

/// An event as it was imported; none where the profile has none of that number
pub(super) fn imported(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    id: i64,
) -> Result<Option<Event>, ActionError> {
    let Some(row) = events::get(r, p, id)? else {
        return Ok(None);
    };
    let Kept(body) = read(r, &row.body)?;
    let map = kinds::body_of(body, d.edition, &mut 0);
    let mut event = Event::read(map, &mut Unread::default());
    event.id = id;
    Ok(Some(event))
}

// ---------------------------------------------------------------- undos

fn signed(pepper: &Pepper, label: &[u8], head: &str, packed: &[u8]) -> String {
    let data = [label, head.as_bytes(), b"\0", packed].concat();
    let mut out = String::with_capacity(64);
    for byte in pepper.mac(&data) {
        // writing to a string doesn't fail
        write!(out, "{byte:02x}").ok(); // weakened: as above
    }
    out
}

/// An undo's rows packed, a dot, and what signs them with `head`, which names the profile: nobody makes one up, and one
/// of another profile's isn't this one's
pub(super) fn seal(pepper: &Pepper, label: &[u8], head: &str, rows: &str) -> String {
    let packed = zlib::pack(rows.as_bytes());
    let sign = signed(pepper, label, head, &packed);
    format!("{}.{sign}", vault::base::encode_url(&packed))
}

/// The rows of an undo this install gave for `head`; none for any other. They are unpacked only once the signature is
/// theirs
pub(super) fn unseal(pepper: &Pepper, label: &[u8], head: &str, token: &str) -> Option<Value> {
    let (packed, sign) = token.split_once('.').unwrap_or((token, ""));
    if !packed.is_ascii() {
        return None;
    }
    let standard = packed.replace('-', "+").replace('_', "/");
    let packed = vault::base::decode_lenient(standard.as_bytes())?;
    if !same(
        sign.as_bytes(),
        signed(pepper, label, head, &packed).as_bytes(),
    ) {
        return None;
    }
    let rows = String::from_utf8(zlib::unpack(&packed, UNPACKED_MOST)?).ok()?;
    let options = pycompat::json::Options {
        max_depth: 128,
        keep_decimals: false,
    };
    let read = pycompat::json::read(&rows, &options).ok()?;
    Some(read.value)
}

/// A value with no spaces, its letters as ASCII: what an undo's rows are packed as
pub(super) fn compact(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(value, style)
}

fn head(p: ProfileId) -> String {
    format!("[{}]", p.0)
}

/// The undo of rows just written; none where nothing changed, or it is longer than one is offered
fn undo_token(pepper: &Pepper, p: ProfileId, rows: Vec<Value>) -> Option<Undo> {
    if rows.is_empty() {
        return None;
    }
    let token = seal(pepper, CHANGE, &head(p), &compact(&Value::Array(rows)));
    (token.len() <= UNDO_MOST).then_some(Undo(token))
}

// ---------------------------------------------------------------- one document's Details

/// A time as a correction takes one: `YYYY-MM-DD`, with `THH:MM` and `:SS` where it has them
fn typed_time(t: &str) -> Option<String> {
    let shape = "dddd-dd-ddTdd:dd:dd";
    let fits = [10, 16, 19].contains(&t.len())
        && t.bytes()
            .zip(shape.bytes())
            .all(|(c, wanted)| match wanted {
                b'd' => c.is_ascii_digit(),
                wanted => c == wanted,
            });
    if !fits || DateTime::parse(t).is_none() {
        return None;
    }
    Some(match t.len() {
        10 => format!("{t}T00:00:00"),
        16 => format!("{t}:00"),
        _ => t.to_owned(),
    })
}

/// The time of day at the start of `rest`, what follows a day: `THH:MM` or `THH:MM:SS`, its digits of any script. One
/// that isn't in ASCII's makes no time a correction takes, and is refused there
fn clock(rest: &str) -> &str {
    // how many bytes a shape takes of `text`; none where it doesn't start so
    let taken = |text: &str, shape: &str| {
        let mut chars = text.chars();
        let mut length = 0;
        for wanted in shape.chars() {
            let c = chars.next()?;
            if c != wanted && !(wanted == 'd' && decimal(c).is_some()) {
                return None;
            }
            length += c.len_utf8();
        }
        Some(length)
    };
    let Some(minutes) = taken(rest, "Tdd:dd") else {
        return "";
    };
    let after = rest.get(minutes..).unwrap_or_default();
    let length = minutes + taken(after, ":dd").unwrap_or_default();
    rest.get(..length).unwrap_or_default()
}

const LAB_KINDS: [&str; 2] = ["lab", "labitem"];

/// What a lab event held as it was imported, by which its correction finds it among those that share its key
fn holds(r: &Read<'_>, p: ProfileId, event: &Event) -> Result<Vec<Value>, ActionError> {
    if !LAB_KINDS.contains(&&*event.kind) {
        return Ok(Vec::new());
    }
    let detail = |id: i64| -> Result<Value, ActionError> {
        let row = events::get(r, p, id)?;
        match row.and_then(|row| row.detail) {
            Some(sealed) => Ok(read(r, &sealed)?.0),
            None => Ok(Value::Null),
        }
    };
    let own = detail(event.id)?;
    let held = match (&*event.kind, &own) {
        ("labitem", own) => rows_held(own),
        (_, Value::Object(own)) => {
            let ids = match own.get("ids") {
                Some(Value::Array(ids)) => ids.as_slice(),
                _ => &[],
            };
            let mut held = std::collections::BTreeSet::new();
            for id in ids {
                if let Value::Int(Int::Small(id)) = id {
                    held.extend(rows_held(&detail(*id)?));
                }
            }
            held
        }
        _ => return Ok(Vec::new()),
    };
    Ok(held.into_iter().map(Value::Str).collect())
}

/// The texts a correction keeps of what its event held; none for nothing
fn held(value: &Object) -> Option<HashSet<&str>> {
    let Some(Value::Array(items)) = value.get("holds") else {
        return None;
    };
    let texts = items.iter().filter_map(|item| match item {
        Value::Str(text) => Some(text.as_str()),
        _ => None,
    });
    Some(texts.collect::<HashSet<_>>()).filter(|held| !held.is_empty())
}

/// Two records of what a rename moved as one: each item's first place and its last (`medications.merged`)
fn merged(a: &Value, b: &Value) -> Value {
    let mut out = Object::new();
    for map in [a, b] {
        let Value::Object(map) = map else { continue };
        for (field, items) in map.iter() {
            let mut list = match out.remove(field.as_str()) {
                Some(Value::Array(list)) => list,
                _ => Vec::new(),
            };
            let Value::Array(items) = items else { continue };
            for item in items {
                let Value::Array(new) = item else { continue };
                let had = list.iter_mut().find_map(|had| match had {
                    Value::Array(had) if had.first() == new.first() => Some(had),
                    _ => None,
                });
                match (had, new.get(2)) {
                    (Some(had), Some(to)) => {
                        had.truncate(2);
                        had.push(to.clone());
                    }
                    _ => list.push(item.clone()),
                }
            }
            out.insert(field.as_str().to_owned(), Value::Array(list));
        }
    }
    Value::Object(out)
}

/// A correction of an event, in the place of an earlier one of its kind (`edits.add`)
struct Correction<'a> {
    event: &'a Event,
    action: &'static str,
    /// What it says besides what the event was
    says: Vec<(&'static str, Value)>,
}

fn correct(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    made: Correction<'_>,
) -> Result<(), ActionError> {
    let Correction {
        event,
        action,
        says,
    } = made;
    let key = key_of(event);
    let target = edit_target(d.ctx(c).pepper, &key);
    let mut was = Object::new();
    for field in ["k", "t", "title"] {
        let value = event.get(field);
        was.insert(field, value.map_or(Value::Null, |v| v.into_owned()));
    }
    let mut value = Object::new();
    value.insert("was", Value::Object(was));
    let holding = holds(w, p, event)?;
    if !holding.is_empty() {
        value.insert("holds", Value::Array(holding));
    }
    for (key, said) in says {
        value.insert(key, said);
    }
    for row in edits::of_profile(w, p)? {
        let row = row?;
        if row.target != target || row.action != action {
            continue;
        }
        let theirs = match &row.value {
            Some(sealed) => object(w, sealed)?,
            None => Object::new(),
        };
        // another import's lab event of that day keeps its own correction
        if let (Some(mine), Some(theirs)) = (held(&value), held(&theirs))
            && mine.is_disjoint(&theirs)
        {
            continue;
        }
        if let Some(moved) = theirs.get("moved").filter(|moved| truthy(moved)) {
            let both = merged(value.get("moved").unwrap_or(&Value::Null), moved);
            value.insert("moved", both);
        }
        edits::delete(w, p, row.id)?;
    }
    let new = edits::New {
        id: None,
        target: &target,
        target_key: &key,
        action,
        other: None,
        other_key: None,
        value: Some(&Kept(Value::Object(value))),
        created_by: user(c).map(|user| user.0),
        at: c.seconds(),
    };
    edits::insert(w, p, &new)?;
    w.bump(p)?;
    Ok(())
}

/// The title and date of the document's first record corrected, each with its line (`edits.py`)
fn retitle(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    event: &Event,
    title: &str,
) -> Result<(), ActionError> {
    let title = strip(title);
    let long = title.chars().nth(TITLE_MOST).is_some();
    if title.is_empty() || long {
        return Err(said(
            Kind::Wrong,
            match (d.edition, long) {
                (Edition::Server, _) => "Give a title of 1 to 300 characters.",
                (Edition::Phone, true) => "That title is too long. 300 characters at most.",
                (Edition::Phone, false) => "Type a title.",
            },
        ));
    }
    let made = Correction {
        event,
        action: "rename",
        says: vec![("title", text(title))],
    };
    correct(d, w, c, p, made)?;
    let mut line = Object::new();
    line.insert("action", text("rename"));
    line.insert("title", imported_title(event));
    line.insert("to", text(title));
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(line))
}

fn imported_title(event: &Event) -> Value {
    event
        .get("title")
        .map_or(Value::Null, |title| title.into_owned())
}

/// The time of day the event is shown at, which a date given for it keeps: its date correction's, else its own
fn clock_of(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    event: &Event,
) -> Result<String, ActionError> {
    let target = edit_target(d.ctx(c).pepper, &key_of(event));
    let mut t = event.t.as_deref().map(str::to_owned);
    for row in edits::of_profile(r, p)? {
        let row = row?;
        if row.target == target && row.action == "date" {
            if let Some(sealed) = &row.value
                && let Some(Value::Str(said)) = object(r, sealed)?.get("t")
                && !said.is_empty()
            {
                t = Some(said.clone());
            }
            break;
        }
    }
    let t = t.unwrap_or_default();
    let day = first(&t, 10).len();
    Ok(clock(t.get(day..).unwrap_or_default()).to_owned())
}

fn redate(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    event: &Event,
    date: &str,
) -> Result<(), ActionError> {
    let t = format!("{date}{}", clock_of(d, w, c, p, event)?);
    let t = typed_time(strip(&t)).ok_or_else(|| {
        said(
            Kind::Wrong,
            "Give the date as YYYY-MM-DD, with a time (THH:MM) if you know it.",
        )
    })?;
    let mut says = vec![("t", Value::Str(t))];
    if LAB_KINDS.contains(&&*event.kind) {
        // what the time is in, beside results whose times have an offset
        let zone = settings::of_person(d, c, w, &["dates.timeZone"])?
            .pop()
            .flatten();
        if let Some(zone @ Value::Str(_)) = zone.filter(truthy) {
            says.push(("tz", zone));
        }
    }
    let made = Correction {
        event,
        action: "date",
        says,
    };
    correct(d, w, c, p, made)?;
    let mut line = Object::new();
    line.insert("action", text("date"));
    line.insert("title", imported_title(event));
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(line))
}

/// What a field holds or is sent as it is compared: as it would be kept
fn alike(field: &str, value: &Value) -> Value {
    let kept = match (field, value) {
        ("note", Value::Str(said)) => text(&entry::note(said)),
        ("title" | "from" | "kept", Value::Str(said)) => text(&entry::folded(said)),
        ("note" | "title" | "from" | "kept", _) => Value::Null,
        (_, value) => value.clone(),
    };
    match truthy(&kept) {
        true => kept,
        false => text(""),
    }
}

/// The fields sent that someone changed since the page read them, to something other than what is sent, with what each
/// holds now
fn since_changed(
    shown: Option<&Event>,
    have: Option<&Object>,
    sent: &Object,
    was: &Object,
) -> Object {
    let field = |event: &Event, key: &str| match event.get(key) {
        Some(value) if truthy(&value) => pycompat::json::py_str(&value),
        _ => String::new(),
    };
    let now = |key: &str| -> Value {
        match key {
            "title" => text(strip(&shown.map(|e| field(e, "title")).unwrap_or_default())),
            "date" => text(first(&shown.map(|e| field(e, "t")).unwrap_or_default(), 10)),
            key => have
                .and_then(|have| have.get(key))
                .cloned()
                .unwrap_or(Value::Null),
        }
    };
    let mut out = Object::new();
    for (key, read) in was.iter() {
        let key = key.as_str();
        let Some(sent) = sent.get(key) else { continue };
        let now = now(key);
        if key == "kind" && !truthy(&now) {
            continue;
        }
        let held = alike(key, &now);
        if held != alike(key, read) && held != alike(key, sent) {
            out.insert(key.to_owned(), now);
        }
    }
    // no key document any more: its Kind is said too, so that saving again sends both
    if out.get("keyKind").is_some_and(|kind| !truthy(kind)) {
        let kind = have.and_then(|have| have.get("kind")).cloned();
        out.insert("kind", kind.unwrap_or(Value::Null));
    }
    out
}

/// What a document's Details were changed to (`doccat.change`): over the row as it is now. A document that becomes a key
/// document is refused past as many as a profile keeps
fn save(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (hash, key): (&str, &str),
    said_of: impl FnOnce(&Object) -> Result<Object, ActionError>,
) -> Result<Option<(i64, Object, Object)>, ActionError> {
    let was = body(w, p, hash)?.unwrap_or_default();
    let now = change::changed(&was, said_of(&was)?, &known(w, p)?).map_err(refusal)?;
    if is_key(&now) && !is_key(&was) {
        let held = rows(w, p)?.iter().filter(|row| is_key(&row.body)).count();
        if held >= KEY_DOCS_MOST {
            return Err(said(Kind::Wrong, TOO_MANY_KEYS));
        }
    }
    let id = put(w, c, p, (hash, key), now.clone(), user(c))?;
    Ok(id.map(|id| (id, was, now)))
}

fn is_key(body: &Object) -> bool {
    matches!(body.get("kind"), Some(Value::Str(kind)) if kind == "key")
}

/// A document's Details changed in what `sent` says: `title`, `date`, and the catalogue's fields, a null or an empty one
/// taken away. `was`: what the page showed of the fields it sends. A change files the document; its suggestions put
/// away and nothing else (`suggest`: false) doesn't, and isn't logged. Gives the undo of a document only filed
pub fn details(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    doc: &DocId,
    sent: &Object,
    was: &Object,
) -> Result<Done<Option<Undo>>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let mut fields = sent.clone();
    let mut typed = |key: &str| match fields.remove(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    };
    let (title, date) = (typed("title"), typed("date"));
    let alone = title.is_none() && date.is_none();
    if fields.is_empty() && alone {
        return Err(said(Kind::Wrong, entry::NOTHING));
    }
    let only =
        |key: &str, value: bool| sent.len() == 1 && sent.get(key) == Some(&Value::Bool(value));
    let quiet = alone && fields.len() == 1 && fields.get("suggest") == Some(&Value::Bool(false));
    act(d, c, p, |w| {
        let opened = shown(d, w, c, p)?;
        let listed = listing_of::listed(opened.records.records());
        let id = listed.get(&*doc.0).and_then(|doc| doc.events.first());
        let event = match id {
            Some(&id) => imported(d, w, p, id)?,
            None => None,
        };
        let event = event.ok_or_else(|| said(Kind::Gone, NO_SUCH))?;
        let key = row_key(&opened, &doc.0)?;
        let hash = key_hash(&keys(d, c), key)?;
        if !was.is_empty() {
            let events = &opened.records.records().events;
            let shown = events.iter().find(|one| one.id == event.id);
            let now = since_changed(shown, body(w, p, &hash)?.as_ref(), sent, was);
            if !now.is_empty() {
                let mut more = Object::new();
                more.insert("now", Value::Object(now));
                let mut stale = Said::new(Kind::Stale, CHANGED);
                stale.more = Some(Box::new(Value::Object(more)));
                return Err(stale.into());
            }
        }
        if let Some(title) = &title {
            retitle(d, w, c, p, &event, title)?;
        }
        if let Some(date) = &date {
            redate(d, w, c, p, &event, date)?;
        }
        if !quiet {
            fields.insert("filed", Value::Bool(true));
        }
        let saved = save(w, c, p, (&hash, key), |_| Ok(fields))?;
        if quiet {
            return Ok(None);
        }
        log(d, w, c, p, "details", 1, None)?;
        let undo = saved.filter(|_| only("filed", true));
        let undo = undo.and_then(|(id, was, now)| change::undo_of(id, &was, &now));
        let rows = undo.into_iter().collect();
        Ok(undo_token(d.ctx(c).pepper, p, rows))
    })
}

// ---------------------------------------------------------------- many documents at once

/// What a change of many documents came to
#[derive(Debug, PartialEq, Eq)]
pub struct Bulk {
    pub changed: usize,
    /// Those no record links any more, as they were sent
    pub missing: Vec<DocId>,
    /// What [`undo`] takes; none where nothing changed, or it would be too long to send
    pub undo: Option<Undo>,
}

/// Several documents changed at once in only what `sent` says (`add_tags`, `remove_tags`, `kind`, `from`, `filed`), and
/// filed. A key document keeps its Kind. Each is worked out before one is written
pub fn bulk(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    docs: &[DocId],
    sent: &Object,
) -> Result<Done<Bulk>, ActionError> {
    act(d, c, p, |w| {
        if sent.get("kind") == Some(&text("key")) {
            return Err(said(
                Kind::Wrong,
                "Key document is set one document at a time, with its legal kind.",
            ));
        }
        let mut seen = HashSet::new();
        let docs: Vec<&DocId> = docs.iter().filter(|doc| seen.insert(&*doc.0)).collect();
        if docs.len() > BULK_MOST {
            return Err(said(Kind::Wrong, "Choose at most 500 documents."));
        }
        if !matches!(sent.get("filed"), None | Some(Value::Bool(_))) {
            return Err(said(Kind::Wrong, "Filed is yes or no."));
        }
        let of = |key: &str| sent.get(key).filter(|tags| truthy(tags));
        let (add, drop) = (of("add_tags"), of("remove_tags"));
        let says = ["kind", "from", "filed"]
            .iter()
            .any(|k| sent.contains_key(k));
        if docs.is_empty() || !(add.is_some() || drop.is_some() || says) {
            return Err(said(Kind::Wrong, entry::NOTHING));
        }
        let known = known(w, p)?;
        let mut change = change::Many {
            said: Object::new(),
            add: change::known_tags(add, &known).map_err(refusal)?,
            drop: change::known_tags(drop, &known).map_err(refusal)?,
        };
        for key in ["kind", "from"] {
            if let Some(value) = sent.get(key) {
                change.said.insert(key, value.clone());
            }
        }
        let opened = whole(d, w, c, p)?;
        let found = opened.as_ref().map(|opened| {
            let listed = listing_of::listed(opened.records.records());
            (listed, &opened.records.filed().keys)
        });
        let keys = keys(d, c);
        let have: HashMap<String, Object> = rows(w, p)?
            .into_iter()
            .map(|row| (row.hash, row.body))
            .collect();
        let none = Object::new();
        let mut missing = Vec::new();
        // two documents of one record have its one row
        let mut met = HashSet::new();
        let mut made: Vec<(String, &str, &Object, Object)> = Vec::new();
        for doc in &docs {
            let key = found.as_ref().and_then(|(listed, keys)| {
                let of = keys.get(&*doc.0).filter(|_| listed.contains_key(&*doc.0));
                of.map(String::as_str)
            });
            let Some((key, hash)) = key.and_then(|key| Some((key, keys.search(key)?))) else {
                missing.push((*doc).clone());
                continue;
            };
            if met.insert(hash.clone()) {
                let was = have.get(&hash).unwrap_or(&none);
                let now = change.changed(was, &known).map_err(refusal)?;
                made.push((hash, key, was, now));
            }
        }
        let mut undo = Vec::new();
        for (hash, key, was, now) in &made {
            let id = put(w, c, p, (hash, key), now.clone(), user(c))?;
            undo.extend(id.and_then(|id| change::undo_of(id, was, now)));
        }
        let changed = docs.len() - missing.len();
        if changed > 0 {
            log(d, w, c, p, "bulk", changed, None)?;
        }
        Ok(Bulk {
            changed,
            missing,
            undo: undo_token(d.ctx(c).pepper, p, undo),
        })
    })
}

/// What the undo of a change came to
#[derive(Debug, PartialEq, Eq)]
pub struct Undone {
    pub restored: usize,
    /// Changed since, and left as they are
    pub kept: usize,
}

/// A change undone, from what [`bulk`] or [`details`] gave for this profile: each row still as the change left it, in
/// what it changed, holds again what it held
pub fn undo(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    token: &str,
) -> Result<Done<Undone>, ActionError> {
    act(d, c, p, |w| {
        let forged = || said(Kind::Wrong, FORGED);
        let rows = unseal(d.ctx(c).pepper, CHANGE, &head(p), token).ok_or_else(forged)?;
        let Value::Array(rows) = rows else {
            return Err(forged());
        };
        let fields: HashMap<i64, &Object> = rows
            .iter()
            .filter_map(|row| match row {
                Value::Array(row) => match row.as_slice() {
                    [Value::Int(Int::Small(id)), Value::Object(fields)] => Some((*id, fields)),
                    _ => None,
                },
                _ => None,
            })
            .collect();
        let known = known(w, p)?;
        let mut ids: Vec<i64> = fields.keys().copied().collect();
        ids.sort_unstable();
        let (mut restored, mut kept) = (0, 0);
        for id in ids {
            let (Some(row), Some(fields)) = (doc_catalog::get(w, p, id)?, fields.get(&id)) else {
                continue;
            };
            match change::undone(&object(w, &row.body)?, fields, &known) {
                None => kept += 1,
                Some(body) => {
                    if body.is_empty() {
                        doc_catalog::delete(w, p, id)?;
                    } else {
                        rewrite(w, p, id, body)?;
                    }
                    restored += 1;
                }
            }
        }
        if restored > 0 {
            w.bump(p)?;
            log(d, w, c, p, "bulk", restored, Some("undo"))?;
        }
        Ok(Undone { restored, kept })
    })
}

// ---------------------------------------------------------------- key documents

/// The document a record's details link to
fn file_of(opened: &Opened, event: i64) -> Option<&str> {
    let Some(Value::Object(details)) = opened.records.records().details.get(&event.to_string())
    else {
        return None;
    };
    match (details.get("type"), details.get("url")) {
        (Some(Value::Str(kind)), Some(Value::Str(url))) if kind == "file" => document_of(url),
        _ => None,
    }
}

/// What a mark of a record changes: its document's row, by the key that is kept under, else the record's own
fn marked(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    may: impl FnOnce(&str) -> Result<(), ActionError>,
    said_of: impl FnOnce(&Object) -> Result<Object, ActionError>,
) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    // put together here where nothing has them yet, and not while others wait to write
    d.records(c, p)?;
    act(d, c, p, |w| {
        let opened = whole(d, w, c, p)?;
        let stored = imported(d, w, p, event)?.ok_or_else(|| said(Kind::Gone, NO_SUCH))?;
        let of_file = opened.as_ref().and_then(|opened| {
            let doc = file_of(opened, event)?;
            row_key(opened, doc).ok()
        });
        let key = of_file.map_or_else(|| key_of(&stored), str::to_owned);
        // of the kind it is shown as: a correction may have moved it among the documents
        let shown = opened.as_ref().and_then(|opened| {
            let events = &opened.records.records().events;
            events.iter().find(|one| one.id == event)
        });
        may(&shown.unwrap_or(&stored).kind)?;
        let hash = key_hash(&keys(d, c), &key)?;
        save(w, c, p, (&hash, &key), said_of)?;
        log(d, w, c, p, "details", 1, None)
    })
}

/// A record's document marked as a key document of this legal kind, or its mark changed; `kept`: where the paper is
pub fn mark(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    kind: &str,
    kept: &str,
) -> Result<Done<()>, ActionError> {
    let may = |shown: &str| match DOC_KINDS.contains(&shown) {
        true => Ok(()),
        false => Err(said(Kind::Wrong, NO_MARK)),
    };
    marked(d, c, p, event, may, |_| Ok(key_entry(kind, kept)))
}

fn key_entry(kind: &str, kept: &str) -> Object {
    let mut change = Object::new();
    change.insert("kind", text("key"));
    change.insert("keyKind", text(kind));
    change.insert("kept", text(kept));
    change.insert("filed", Value::Bool(true));
    change
}

/// A record's document no key document any more
pub fn unmark(d: &Desk, c: &Call<'_>, p: ProfileId, event: i64) -> Result<Done<()>, ActionError> {
    let gone = |was: &Object| {
        if !is_key(was) {
            return Err(said(Kind::Gone, NOT_MARKED));
        }
        let mut change = Object::new();
        change.insert("kind", Value::Null);
        change.insert("keyKind", Value::Null);
        Ok(change)
    };
    marked(d, c, p, event, |_| Ok(()), gone)
}

/// The key each mark's row is written under: that of the record it finds, its document's where it holds a file; its own
/// where no record answers to it
fn kept_under(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    marks: &Object,
) -> Result<HashMap<String, String>, ActionError> {
    let mut found: HashMap<String, (usize, String)> = HashMap::new();
    let opened = whole(d, w, c, p)?;
    let events = opened.iter().flat_map(|o| &o.records.records().events);
    for event in events {
        let doc = opened
            .as_ref()
            .and_then(|o| Some((o, file_of(o, event.id)?)));
        if doc.is_none() && !DOC_KINDS.contains(&&*event.kind) {
            continue;
        }
        let Some(stored) = imported(d, w, p, event.id)? else {
            continue;
        };
        // found by the keys it was imported with, and as it is shown
        let own = records::base::identity::keys_of(&stored);
        let mut shown = event.clone();
        let idents = own.iter().map(|key| text(key)).collect();
        shown.rest.insert(IDENT, Value::Array(idents));
        let key = doc.and_then(|(o, doc)| row_key(o, doc).ok().map(str::to_owned));
        let key = key.unwrap_or_else(|| key_of(&stored));
        for (rank, mark) in marked_keys(&shown).into_iter().enumerate() {
            if marks.contains_key(&mark) && found.get(&mark).is_none_or(|(had, _)| rank < *had) {
                found.insert(mark, (rank, key.clone()));
            }
        }
    }
    Ok(found
        .into_iter()
        .map(|(mark, (_, key))| (mark, key))
        .collect())
}

/// An entry with a line in its note for each mark its one legal kind couldn't hold, where the note has room
fn also_marked(mut body: Object, marks: &[&Object]) -> Object {
    let word = |mark: &Object, key: &str| match mark.get(key) {
        Some(Value::Str(said)) => said.clone(),
        _ => String::new(),
    };
    for mark in marks {
        let kind = word(mark, "kind");
        let named = entry::KEY_KINDS.iter().find(|(k, _)| *k == kind);
        let kept = word(mark, "kept");
        let at = match kept.is_empty() {
            true => String::new(),
            false => format!(" (kept at {kept})"),
        };
        let line = format!(
            "Also marked as {}{at} before this version.",
            named.map_or(kind.as_str(), |(_, words)| words)
        );
        let note = word(&body, "note");
        if note.split('\n').any(|one| one == line) {
            continue;
        }
        let more = match note.is_empty() {
            true => line,
            false => format!("{note}\n{line}"),
        };
        if more.chars().nth(NOTE_MOST).is_none() {
            body.insert("note", Value::Str(more));
        }
    }
    body
}

/// The marks of the old setting `keyDocs`, each made the row of its document; one that has a row already keeps it as it
/// is (`doccat.move_profile`). Asked by [`settings::move_marks`] as the setting is saved, which empties it after
pub(crate) fn keep_marks(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    marks: &Object,
) -> Result<(), ActionError> {
    let under = kept_under(d, w, c, p, marks)?;
    let mut made: Vec<(&str, Object, Vec<&Object>)> = Vec::new();
    let word = |mark: &Object, key: &str| match mark.get(key) {
        Some(Value::Str(said)) => said.clone(),
        _ => String::new(),
    };
    // a mark under the record's own key before one found otherwise
    for own in [true, false] {
        for (mark, says) in marks.iter() {
            let key = under
                .get(mark.as_str())
                .map_or(mark.as_str(), String::as_str);
            let Value::Object(says) = says else { continue };
            if (key == mark.as_str()) != own {
                continue;
            }
            let (kind, kept) = (word(says, "kind"), word(says, "kept"));
            match made.iter_mut().find(|(one, _, _)| *one == key) {
                None => {
                    let change = Value::Object(key_entry(&kind, &kept));
                    let body = entry::clean(&change, &HashSet::new(), None).map_err(refusal)?;
                    made.push((key, body, Vec::new()));
                }
                Some((_, body, also)) => {
                    if (kind, kept) != (word(body, "keyKind"), word(body, "kept")) {
                        also.push(says);
                    }
                }
            }
        }
    }
    let hashes = keys(d, c);
    let have = rows(w, p)?;
    let mut new = Vec::new();
    for (key, body, also) in made {
        let hash = key_hash(&hashes, key)?;
        if !have.iter().any(|row| row.hash == hash) {
            new.push((hash, key, also_marked(body, &also)));
        }
    }
    let held = have.iter().filter(|row| is_key(&row.body)).count();
    if !new.is_empty() && held + new.len() > KEY_DOCS_MOST {
        return Err(said(Kind::Wrong, TOO_MANY_KEYS));
    }
    for (hash, key, body) in new {
        put(w, c, p, (&hash, key), body, None)?;
    }
    Ok(())
}

// ---------------------------------------------------------------- a key that moves

/// The profile's rows and both sides of its links moved from each old key of `moves` to its new one, as its corrections
/// are (`doccat.move_keys`), so that a document keeps what is said of it and a link its record. What is under the new key
/// already wins. With `left`, a row that can't be moved is named there and the rest go on; else it ends the write.
/// Returns how many rows moved
pub(crate) fn move_keys(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    moves: &[(String, String)],
    mut left: Option<&mut Vec<String>>,
) -> Result<usize, ActionError> {
    let hashes = keys(d, c);
    let mut of_docs: HashMap<String, (&str, String)> = HashMap::new();
    let mut of_records: HashMap<String, (&str, String)> = HashMap::new();
    for (old, new) in moves.iter().filter(|(old, new)| old != new) {
        let (Some(was), Some(to)) = (hashes.search(old), hashes.search(new)) else {
            continue;
        };
        of_docs.insert(was, (new, to));
        of_records.insert(
            links::event_hash(&hashes, old),
            (new, links::event_hash(&hashes, new)),
        );
    }
    if of_docs.is_empty() {
        return Ok(0);
    }
    let mut lost = |what: String, error: ActionError| match left.as_deref_mut() {
        Some(left) => {
            left.push(what);
            Ok(())
        }
        None => Err(error),
    };
    let (mut moved, mut changed) = (0, false);
    let mut catalogue = Vec::new();
    for row in doc_catalog::of_profile(w, p)? {
        let row = row?;
        catalogue.push((row.key_hash, row.id));
    }
    catalogue.sort();
    for (hash, id) in catalogue {
        let Some((new, to)) = of_docs.get(&hash) else {
            continue;
        };
        if rows_of::kept(w, p, to)?.is_some() {
            doc_catalog::delete(w, p, id)?;
        } else {
            let (key, to) = ((*new).to_owned(), to.as_str());
            let change = [
                doc_catalog::Change::KeyHash(to),
                doc_catalog::Change::Key(&key),
            ];
            doc_catalog::update(w, p, id, &change)?;
            moved += 1;
        }
        changed = true;
    }
    // by their records' hashes, as 0.4.2 meets them: which of two that come under one key stays is the first's to say
    for records in [false, true] {
        let mut links = Vec::new();
        for row in doc_links::of_profile(w, p)? {
            let row = row?;
            links.push((row.rec_hash, row.id));
        }
        links.sort();
        for (_, id) in links {
            let Some(row) = doc_links::get(w, p, id)? else {
                continue;
            };
            let found = match records {
                false => of_docs.get(&row.doc_hash),
                true => of_records.get(&row.rec_hash),
            };
            let Some((new, to)) = found else { continue };
            let mut body = match object(w, &row.body) {
                Ok(body) => body,
                Err(error) => {
                    lost(format!("document link {id}"), error)?;
                    continue;
                }
            };
            let (doc, rec) = match records {
                false => (to, &row.rec_hash),
                true => (&row.doc_hash, to),
            };
            if rows_of::link(w, p, doc, rec)?.is_some() {
                doc_links::delete(w, p, id)?;
            } else {
                if records {
                    body.insert("rec", records::docs::links::event_reference(new));
                    moved += 1;
                } else if body.contains_key("doc") {
                    body.insert("doc", text(new));
                }
                let body = Kept(Value::Object(body));
                let change = [
                    doc_links::Change::DocHash(doc),
                    doc_links::Change::RecHash(rec),
                    doc_links::Change::Body(&body),
                ];
                doc_links::update(w, p, id, &change)?;
            }
            changed = true;
        }
    }
    if changed {
        w.bump(p)?;
    }
    Ok(moved)
}

// ---------------------------------------------------------------- the list of documents

/// The documents of the records
#[derive(Debug)]
pub struct Listed {
    /// The records' revision they are of
    pub rev: Option<Rev>,
    /// Newest first
    pub docs: Vec<Object>,
    /// How many of the records' events, and of what they hold, couldn't be read: documents may be missing for it, or
    /// stand under another record
    pub left_out: u64,
}

/// Every document the records link to, as the Documents page lists them; none where there is nothing. No file is read
/// but for its size. `reads_text`: there is something here to read documents' text with
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId, reads_text: bool) -> Result<Listed, ActionError> {
    let Some(opened) = d.opened(c, p)? else {
        let rev = d.see(c, p, Role::Viewer, |r| Ok(profiles::records_rev(r, p)?))?;
        return Ok(Listed {
            rev: rev.map(Rev),
            docs: Vec::new(),
            left_out: 0,
        });
    };
    let records = opened.records.records();
    let listed = listing_of::listed(records);
    let docs = d.see(c, p, Role::Viewer, |r| {
        let files = d.files(r, p)?;
        let why = listing_of::why_not(
            &opened.rows,
            &listed,
            &listing_of::bills(records),
            opened.records.typed_alone(),
            &files,
        );
        let size = |path: &str| {
            let path = path.into();
            files.size(&FileRef::Document { path, part: None })
        };
        let of = Listing {
            records,
            listed: &listed,
            links: &opened.records.filed().links,
            why: &why,
            reads: Reads {
                edition: d.edition,
                available: reads_text,
            },
            size: &size,
        };
        Ok(listing_of::listing(&opened.rows, &of))
    })?;
    Ok(Listed {
        rev: Some(opened.rev),
        docs,
        left_out: left_out(&opened.rows),
    })
}

// read here until the actions that use them are written
const _: () = {
    let _ = (Brought::check, tags_back, load_back); // weakened: only names them
    let _ = Tags::default; // weakened: only names it
    let _ = move_keys; // weakened: only names it
};
const _: fn(&Load<'_>) = |load| {
    let _ = (load.d, load.c, load.p, load.rules, load.ids); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/docs.rs"]
mod tests;
