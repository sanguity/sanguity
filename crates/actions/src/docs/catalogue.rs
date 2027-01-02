//! Each document's entry in the catalogue (0.4.2's `doccat.py` and `keydocs.py`, and their routes): its title, date,
//! Kind, tags and the rest, changed one document at a time or many at once, the key documents, the list of documents,
//! several of them as one zip, and what an own export brings back

use pycompat::json::{Object, Style, Value, write};
use records::snapshot::records::Event;
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;
use vault::password::Pepper;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done, Rev};

/// The longest undo of a change that is offered, in characters: a request takes no more
pub const UNDO_MOST: usize = 48_000;

pub(super) fn keys(d: &Desk, c: &Call<'_>) -> SourceKeys {
    SourceKeys::from(d.ctx(c).pepper)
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

/// A value with no spaces, its letters as ASCII: what an undo's rows are packed as
pub(super) fn compact(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(value, style)
}

/// The undo of rows just written; none where nothing changed, or it is longer than one is offered
fn undo_token(pepper: &Pepper, p: ProfileId, rows: Vec<Value>) -> Option<String> {
    let _ = (pepper, p, rows); // weakened: only names them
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
    let _ = (d, w, c, p); // weakened: only names them
    let _ = (made.event, made.action, made.says); // weakened: only names them
    Ok(())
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
) -> Result<Done<Option<String>>, ActionError> {
    let _ = (d, c, p, doc, sent, was); // weakened: only names them
    Ok(Done {
        value: None,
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

/// The documents of the records
#[derive(Debug)]
pub struct Listed {
    /// The records' revision they are of
    pub rev: Option<Rev>,
    /// Newest first
    pub docs: Vec<Object>,
}

/// Every document the records link to, as the Documents page lists them; none where there is nothing. No file is read
/// but for its size. `reads_text`: there is something here to read documents' text with
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId, reads_text: bool) -> Result<Listed, ActionError> {
    let _ = (d, c, p, reads_text); // weakened: only names them
    Ok(Listed {
        rev: None,
        docs: Vec::new(),
    })
}

// called by the actions, once they are written
const _: () = {
    let _ = undo_token; // weakened: only names it
    let _ = keys; // weakened: only names it
    let _ = compact; // weakened: only names it
    let _ = merged; // weakened: only names it
    let _ = put; // weakened: only names it
    let _ = imported; // weakened: only names it
    let _ = correct; // weakened: only names it
};

#[cfg(test)]
#[path = "../../tests/unit/docs.rs"]
mod tests;
