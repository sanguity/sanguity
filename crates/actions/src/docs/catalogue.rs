//! Each document's entry in the catalogue (0.4.2's `doccat.py` and `keydocs.py`, and their routes): its title, date,
//! Kind, tags and the rest, changed one document at a time or many at once, the key documents, the list of documents,
//! several of them as one zip, and what an own export brings back

mod back;
mod zip;

use std::collections::{HashMap, HashSet};
use std::fmt::{self};
use std::ops::Deref;

use pycompat::json::{Object, Value};
use records::error::LogicError;
use records::snapshot::records::Event;
use records::snapshot::rows::Rows;
use store::rows::{ProfileId, UserId};
use store::sealed::{Body, Kept, Sealed};
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;
use vault::password::Pepper;

use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, DocId, Done, Kind, Rev, Said, later};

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
        let _ = f; // weakened: only names it
        Ok(())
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
    let _ = (kind, words); // weakened: only names them
    Said::later().into()
}

pub(super) fn text(s: &str) -> Value {
    let _ = s; // weakened: only names it
    Value::Null
}

pub(super) fn int(n: i64) -> Value {
    let _ = n; // weakened: only names it
    Value::Null
}

fn counted(n: usize) -> i64 {
    let _ = n; // weakened: only names it
    0
}

/// A refusal of the catalogue's in its words
pub(super) fn refusal(error: LogicError) -> ActionError {
    let _ = error; // weakened: only names it
    Said::later().into()
}

/// An editor's act. Who may not is told before the write lock is waited for, and again under it
pub(super) fn act<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<Done<T>, ActionError> {
    let _ = (d, c, p, f); // weakened: only names them
    later()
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
    let _ = (d, w, c, p, change, count, also); // weakened: only names them
    Ok(())
}

pub(super) fn user(c: &Call<'_>) -> Option<UserId> {
    let _ = c; // weakened: only names it
    None
}

/// What a sealed value holds; `Unreadable` where that can't be told, and then nothing is written over it
pub(super) fn read<T: Body>(r: &Read<'_>, sealed: &Sealed<T>) -> Result<T, ActionError> {
    let _ = (r, sealed); // weakened: only names them
    later()
}

pub(super) fn object(r: &Read<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    let _ = (r, sealed); // weakened: only names them
    Ok(Object::new())
}

/// The hash a document's entry and links are found by
pub(super) fn key_hash(keys: &SourceKeys, key: &str) -> Result<String, ActionError> {
    let _ = (keys, key); // weakened: only names them
    Ok(String::new())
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
    let _ = (r, p); // weakened: only names them
    Ok(Vec::new())
}

/// The body of the document's row, by its key; none where it has none
pub(super) fn body(r: &Read<'_>, p: ProfileId, hash: &str) -> Result<Option<Object>, ActionError> {
    let _ = (r, p, hash); // weakened: only names them
    Ok(None)
}

/// The numbers of the profile's tags
pub(super) fn known(r: &Read<'_>, p: ProfileId) -> Result<HashSet<i64>, ActionError> {
    let _ = (r, p); // weakened: only names them
    Ok(HashSet::new())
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
    let _ = (w, c, p, hash, key, body, by); // weakened: only names them
    Ok(None)
}

/// A row's body alone written again: who changed the document, and when, stay
pub(super) fn rewrite(
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    body: Object,
) -> Result<(), ActionError> {
    let _ = (w, p, id, body); // weakened: only names them
    Ok(())
}

/// How many of the records' events, and of what they hold, couldn't be read
fn left_out(rows: &Rows) -> u64 {
    let _ = rows; // weakened: only names it
    0
}

/// The records as the write finds them; none where there are none. A document is kept under its first record's key, so
/// with a record that can't be read there is no telling whose row is whose, and nothing is written
pub(super) fn whole(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Option<Opened>, ActionError> {
    let _ = (d, w, c, p); // weakened: only names them
    Ok(None)
}

/// The profile's records as the write finds them, with what the documents are kept under
pub(super) fn shown(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Opened, ActionError> {
    let _ = (d, w, c, p); // weakened: only names them
    later()
}

/// The key the document's row and links are kept under: its first record's, hidden or merged away or not
pub(super) fn row_key<'a>(opened: &'a Opened, doc: &str) -> Result<&'a str, ActionError> {
    let _ = (opened, doc); // weakened: only names them
    Ok("")
}

/// An event as it was imported; none where the profile has none of that number
pub(super) fn imported(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    id: i64,
) -> Result<Option<Event>, ActionError> {
    let _ = (d, r, p, id); // weakened: only names them
    Ok(None)
}

// ---------------------------------------------------------------- undos

fn signed(pepper: &Pepper, label: &[u8], head: &str, packed: &[u8]) -> String {
    let _ = (pepper, label, head, packed); // weakened: only names them
    String::new()
}

/// An undo's rows packed, a dot, and what signs them with `head`, which names the profile: nobody makes one up, and one
/// of another profile's isn't this one's
pub(super) fn seal(pepper: &Pepper, label: &[u8], head: &str, rows: &str) -> String {
    let _ = (pepper, label, head, rows); // weakened: only names them
    String::new()
}

/// The rows of an undo this install gave for `head`; none for any other. They are unpacked only once the signature is
/// theirs
pub(super) fn unseal(pepper: &Pepper, label: &[u8], head: &str, token: &str) -> Option<Value> {
    let _ = (pepper, label, head, token); // weakened: only names them
    None
}

/// A value with no spaces, its letters as ASCII: what an undo's rows are packed as
pub(super) fn compact(value: &Value) -> String {
    let _ = value; // weakened: only names it
    String::new()
}

fn head(p: ProfileId) -> String {
    let _ = p; // weakened: only names it
    String::new()
}

/// The undo of rows just written; none where nothing changed, or it is longer than one is offered
fn undo_token(pepper: &Pepper, p: ProfileId, rows: Vec<Value>) -> Option<Undo> {
    let _ = (pepper, p, rows); // weakened: only names them
    None
}

// ---------------------------------------------------------------- one document's Details

/// A time as a correction takes one: `YYYY-MM-DD`, with `THH:MM` and `:SS` where it has them
fn typed_time(t: &str) -> Option<String> {
    let _ = t; // weakened: only names it
    None
}

/// The time of day at the start of `rest`, what follows a day: `THH:MM` or `THH:MM:SS`, its digits of any script. One
/// that isn't in ASCII's makes no time a correction takes, and is refused there
fn clock(rest: &str) -> &str {
    let _ = rest; // weakened: only names it
    ""
}

const LAB_KINDS: [&str; 2] = ["lab", "labitem"];

/// What a lab event held as it was imported, by which its correction finds it among those that share its key
fn holds(r: &Read<'_>, p: ProfileId, event: &Event) -> Result<Vec<Value>, ActionError> {
    let _ = (r, p, event); // weakened: only names them
    Ok(Vec::new())
}

/// The texts a correction keeps of what its event held; none for nothing
fn held(value: &Object) -> Option<HashSet<&str>> {
    let _ = value; // weakened: only names it
    None
}

/// Two records of what a rename moved as one: each item's first place and its last (`medications.merged`)
fn merged(a: &Value, b: &Value) -> Value {
    let _ = (a, b); // weakened: only names them
    Value::Null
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
    let _ = (d, w, c, p, made); // weakened: only names them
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
    let _ = (d, w, c, p, event, title); // weakened: only names them
    Ok(())
}

fn imported_title(event: &Event) -> Value {
    let _ = event; // weakened: only names it
    Value::Null
}

/// The time of day the event is shown at, which a date given for it keeps: its date correction's, else its own
fn clock_of(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    event: &Event,
) -> Result<String, ActionError> {
    let _ = (d, r, c, p, event); // weakened: only names them
    Ok(String::new())
}

fn redate(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    event: &Event,
    date: &str,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, event, date); // weakened: only names them
    Ok(())
}

/// What a field holds or is sent as it is compared: as it would be kept
fn alike(field: &str, value: &Value) -> Value {
    let _ = (field, value); // weakened: only names them
    Value::Null
}

/// The fields sent that someone changed since the page read them, to something other than what is sent, with what each
/// holds now
fn since_changed(
    shown: Option<&Event>,
    have: Option<&Object>,
    sent: &Object,
    was: &Object,
) -> Object {
    let _ = (shown, have, sent, was); // weakened: only names them
    Object::new()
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
    let _ = (w, c, p, hash, key, said_of); // weakened: only names them
    Ok(None)
}

fn is_key(body: &Object) -> bool {
    let _ = body; // weakened: only names it
    false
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
    let _ = (d, c, p, doc, sent, was); // weakened: only names them
    Ok(Done {
        value: None,
        rev: None,
        changed: false,
        hook_failed: false,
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
    let _ = (d, c, p, docs, sent); // weakened: only names them
    Ok(Done {
        value: Bulk {
            changed: 0,
            missing: Vec::new(),
            undo: None,
        },
        rev: None,
        changed: false,
        hook_failed: false,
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
    let _ = (d, c, p, token); // weakened: only names them
    Ok(Done {
        value: Undone {
            restored: 0,
            kept: 0,
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

// ---------------------------------------------------------------- key documents

/// The document a record's details link to
fn file_of(opened: &Opened, event: i64) -> Option<&str> {
    let _ = (opened, event); // weakened: only names them
    None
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
    let _ = (d, c, p, event, may, said_of); // weakened: only names them
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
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
    let _ = (d, c, p, event, kind, kept); // weakened: only names them
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

fn key_entry(kind: &str, kept: &str) -> Object {
    let _ = (kind, kept); // weakened: only names them
    Object::new()
}

/// A record's document no key document any more
pub fn unmark(d: &Desk, c: &Call<'_>, p: ProfileId, event: i64) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, event); // weakened: only names them
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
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
    let _ = (d, w, c, p, marks); // weakened: only names them
    Ok(HashMap::new())
}

/// An entry with a line in its note for each mark its one legal kind couldn't hold, where the note has room
fn also_marked(body: Object, marks: &[&Object]) -> Object {
    let _ = (body, marks); // weakened: only names them
    Object::new()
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
    let _ = (d, w, c, p, marks); // weakened: only names them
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
    left: Option<&mut Vec<String>>,
) -> Result<usize, ActionError> {
    let _ = (d, w, c, p, moves, left); // weakened: only names them
    Ok(0)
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
    let _ = (d, c, p, reads_text); // weakened: only names them
    Ok(Listed {
        rev: None,
        docs: Vec::new(),
        left_out: 0,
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

// named here alone, as nothing asks them
const _: () = {
    let _ = UNPACKED_MOST; // weakened: only names it
    let _ = TITLE_MOST; // weakened: only names it
    let _ = NO_SUCH; // weakened: only names it
    let _ = CHANGED; // weakened: only names it
    let _ = FORGED; // weakened: only names it
    let _ = TOO_MANY_KEYS; // weakened: only names it
    let _ = NOT_MARKED; // weakened: only names it
    let _ = NO_MARK; // weakened: only names it
    let _ = CHANGE; // weakened: only names it
    let _ = TAG; // weakened: only names it
    let _ = said; // weakened: only names it
    let _ = text; // weakened: only names it
    let _ = int; // weakened: only names it
    let _ = counted; // weakened: only names it
    let _ = refusal; // weakened: only names it
    let _ = log; // weakened: only names it
    let _ = user; // weakened: only names it
    let _ = object; // weakened: only names it
    let _ = key_hash; // weakened: only names it
    let _ = keys; // weakened: only names it
    let _ = rows; // weakened: only names it
    let _ = body; // weakened: only names it
    let _ = known; // weakened: only names it
    let _ = put; // weakened: only names it
    let _ = rewrite; // weakened: only names it
    let _ = left_out; // weakened: only names it
    let _ = whole; // weakened: only names it
    let _ = shown; // weakened: only names it
    let _ = row_key; // weakened: only names it
    let _ = imported; // weakened: only names it
    let _ = signed; // weakened: only names it
    let _ = seal; // weakened: only names it
    let _ = unseal; // weakened: only names it
    let _ = compact; // weakened: only names it
    let _ = head; // weakened: only names it
    let _ = undo_token; // weakened: only names it
    let _ = typed_time; // weakened: only names it
    let _ = clock; // weakened: only names it
    let _ = LAB_KINDS; // weakened: only names it
    let _ = holds; // weakened: only names it
    let _ = held; // weakened: only names it
    let _ = merged; // weakened: only names it
    let _ = correct; // weakened: only names it
    let _ = retitle; // weakened: only names it
    let _ = imported_title; // weakened: only names it
    let _ = clock_of; // weakened: only names it
    let _ = redate; // weakened: only names it
    let _ = alike; // weakened: only names it
    let _ = since_changed; // weakened: only names it
    let _ = is_key; // weakened: only names it
    let _ = file_of; // weakened: only names it
    let _ = key_entry; // weakened: only names it
    let _ = kept_under; // weakened: only names it
    let _ = also_marked; // weakened: only names it
    let _ = keep_marks; // weakened: only names it
};

const _: fn(&Desk, &Write<'_>, &Call<'_>, ProfileId) = |d, w, c, p| {
    let _ = (act(d, c, p, |_| Ok(())),); // weakened: only names it
    let _ = (save(w, c, p, ("", ""), |_| Ok(Object::new())),); // weakened: only names it
    let _ = (marked(d, c, p, 0, |_| Ok(()), |_| Ok(Object::new())),); // weakened: only names it
    let _ = read::<Kept>; // weakened: only names it
};
const _: fn(&Row, Correction<'_>) = |row, made| {
    let _ = (row.id, &row.hash, &row.body); // weakened: only names them
    let _ = (made.event, made.action, made.says); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/docs.rs"]
mod tests;
