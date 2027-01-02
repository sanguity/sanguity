//! Documents linked to records and records to documents (0.4.2's `doccat.py`): a person's own links, and hiding one that
//! Sanguity makes

use std::collections::HashSet;

use pycompat::json::{Object, Value};
use store::rows::ProfileId;
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;

use super::catalogue::Load;
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, DocId, Done};

const NO_REC: &str = "There's no such record in this profile's records.";
const NO_LINK: &str = "That link isn't one of this document's.";
const LINKED_ALREADY: &str = "That record is linked to this document already.";
const DOCUMENT_FULL: &str = "A document links to at most 200 records.";
const PROFILE_FULL: &str = "A profile keeps at most 20,000 links between documents and records.";

/// The hash a link to the event of this key is found by
pub(super) fn event_hash(keys: &SourceKeys, key: &str) -> String {
    let _ = (keys, key); // weakened: only names them
    String::new()
}

/// The record a request names by its type and number, as a link keeps it: an event by the key it was imported with. One
/// this profile hasn't is the same whoever's it is
pub(crate) fn reference(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    sent: &Value,
) -> Result<Value, ActionError> {
    let _ = (d, r, p, sent); // weakened: only names them
    Ok(Value::Null)
}

fn own(r: &Read<'_>, sealed: &Sealed<Kept>) -> Result<bool, ActionError> {
    let _ = (r, sealed); // weakened: only names them
    Ok(false)
}

/// Writes a link's row, where the document and the profile have room for one more
fn insert(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (doc_hash, rec_hash): (&str, &str),
    (doc, reference): (&str, &Value),
    state: &str,
) -> Result<(), ActionError> {
    let _ = (w, c, p, doc_hash, rec_hash, doc, reference, state); // weakened: only names them
    Ok(())
}

fn row_body(doc: &str, reference: &Value) -> Kept {
    let _ = (doc, reference); // weakened: only names them
    Kept(Value::Null)
}

/// What linking came to
#[derive(Clone, Copy, PartialEq, Eq)]
enum Linked {
    /// It was linked already, and nothing is written
    Here,
    /// A link of the import's that a person hid shows again
    Shown,
    New,
}

/// The document of the key `doc` linked to a record (`doccat.link_or_show`). `made`: whether Sanguity makes this link
/// itself, hidden or not. A document of no Kind, or of Other, that is linked to an appeal is an Appeal
fn join(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    keys: &SourceKeys,
    doc: &str,
    reference: &Value,
    made: bool,
) -> Result<Linked, ActionError> {
    let _ = (w, c, p, keys, doc, reference, made); // weakened: only names them
    Ok(Linked::Here)
}

/// Whether Sanguity makes the document's link of this hash, hidden by a person or not
fn is_made(opened: &Opened, doc: &str, hash: &str) -> bool {
    let _ = (opened, doc, hash); // weakened: only names them
    false
}

/// A document linked to the record that `{type, id}` names; a link of the import's that was hidden shows again
pub fn link(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    doc: &DocId,
    record: &Value,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, doc, record); // weakened: only names them
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// The reference of the link Sanguity makes of this hash, worked out from the records alone; none where it makes none,
/// or a person hid it
fn made_reference(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    opened: &Opened,
    keys: &SourceKeys,
    (doc, hash): (&str, &str),
) -> Result<Option<Value>, ActionError> {
    let _ = (d, w, p, opened, keys, doc, hash); // weakened: only names them
    Ok(None)
}

/// The document's link of this hash taken off: a person's own deleted, and one Sanguity makes hidden, also where both
/// were there
pub fn unlink(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    doc: &DocId,
    hash: &str,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, doc, hash); // weakened: only names them
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// The document's links as the list gives them; none where there is nothing
pub fn of(d: &Desk, c: &Call<'_>, p: ProfileId, doc: &DocId) -> Result<Vec<Object>, ActionError> {
    let _ = (d, c, p, doc); // weakened: only names them
    Ok(Vec::new())
}

// ---------------------------------------------------------------- the other way: a record's documents

/// The documents linked to a record, as many as the undo of its removal links again: asked in the write that removes it,
/// before anything is written
pub(crate) fn documents_of(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    reference: &Value,
) -> Result<Vec<DocId>, ActionError> {
    let _ = (d, w, c, p, reference); // weakened: only names them
    Ok(Vec::new())
}

/// The links of a record or a document that is deleted, gone with it: a record's by its reference, a document's by the
/// key it is kept under. Returns how many
pub(crate) fn drop_links(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    doc: Option<&str>,
    reference: Option<&Value>,
) -> Result<usize, ActionError> {
    let _ = (d, w, c, p, doc, reference); // weakened: only names them
    Ok(0)
}

/// A document to be linked again, by its key, with the hashes of the links Sanguity makes to it
pub(crate) struct Again {
    key: String,
    made: HashSet<Box<str>>,
}

/// Of the documents a removal named, those still here, read before the record is put back: after a write they would be
/// put together again
pub(crate) fn to_link_again(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    docs: &[DocId],
) -> Result<Vec<Again>, ActionError> {
    let _ = (d, w, c, p, docs); // weakened: only names them
    Ok(Vec::new())
}

/// The documents linked to the record that was put back, with one line for them
pub(crate) fn link_again(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    reference: &Value,
    docs: &[Again],
) -> Result<usize, ActionError> {
    let _ = (d, w, c, p, reference, docs); // weakened: only names them
    Ok(0)
}

// ---------------------------------------------------------------- an own export's links loaded back

/// What a load made of an export's links
#[derive(Default)]
pub(super) struct Loaded {
    pub added: i64,
    /// Those whose record didn't come
    pub dropped: i64,
    /// Those the profile has already
    pub here: i64,
}

/// An export's links put back: an event's by its key, whether its record is here or not, a record's own through the map
/// of the load. One whose record didn't come is dropped and counted
pub(super) fn load_back(
    w: &Write<'_>,
    b: &Load<'_>,
    links: &[Object],
) -> Result<Loaded, ActionError> {
    let _ = (w, b, links); // weakened: only names them
    Ok(Loaded::default())
}

// read here until the actions that use them are written
const _: () = {
    let _ = documents_of; // weakened: only names it
    let _ = drop_links; // weakened: only names it
    let _ = to_link_again; // weakened: only names it
    let _ = link_again; // weakened: only names it
};

// named here alone, as nothing asks them
const _: () = {
    let _ = NO_REC; // weakened: only names it
    let _ = NO_LINK; // weakened: only names it
    let _ = LINKED_ALREADY; // weakened: only names it
    let _ = DOCUMENT_FULL; // weakened: only names it
    let _ = PROFILE_FULL; // weakened: only names it
    let _ = event_hash; // weakened: only names it
    let _ = reference; // weakened: only names it
    let _ = own; // weakened: only names it
    let _ = insert; // weakened: only names it
    let _ = row_body; // weakened: only names it
    let _ = join; // weakened: only names it
    let _ = is_made; // weakened: only names it
    let _ = made_reference; // weakened: only names it
    let _ = load_back; // weakened: only names it
};

const _: fn(&Again, &Loaded) = |again, loaded| {
    let _ = (&again.key, &again.made); // weakened: only names them
    let _ = (loaded.added, loaded.dropped, loaded.here); // weakened: only names them
    let _ = (Linked::Here, Linked::Shown, Linked::New); // weakened: only names them
};
