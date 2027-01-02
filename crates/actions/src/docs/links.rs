//! Documents linked to records and records to documents (0.4.2's `doccat.py`): a person's own links, and hiding one that
//! Sanguity makes

use pycompat::json::{Object, Value};
use store::rows::ProfileId;
use store::tx::{Read, Write};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done};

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
pub(crate) struct Again;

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

// called by other areas' actions, once they are written
const _: () = {
    let _ = reference; // weakened: only names it
    let _ = documents_of; // weakened: only names it
    let _ = drop_links; // weakened: only names it
    let _ = to_link_again; // weakened: only names it
    let _ = link_again; // weakened: only names it
    let _ = Again; // weakened: only names it
};
