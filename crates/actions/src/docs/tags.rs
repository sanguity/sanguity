//! The profile's tags for documents (0.4.2's `doccat.py`): made, changed, deleted, and brought back by the undo a
//! deletion gave

use std::fmt;
use std::ops::Deref;

use pycompat::json::{Object, Value};
use records::docs::catalogue::Tag;
use store::rows::ProfileId;
use store::tx::{Read, Write};
use vault::password::Pepper;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Said};

const FORGED: &str = "That Undo isn't the one this tag's deletion gave, so nothing was changed.";

/// The profile's tags, as they are stored
pub(super) fn held(r: &Read<'_>, p: ProfileId) -> Result<Vec<Tag>, ActionError> {
    let _ = (r, p); // weakened: only names them
    Ok(Vec::new())
}

/// The profile's tags by name, capitals ignored, each with how many documents hold it
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Vec<Object>, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    Ok(Vec::new())
}

/// The tag `id` of the profile; the same words for one that isn't there and another profile's
fn one(r: &Read<'_>, p: ProfileId, id: i64) -> Result<Tag, ActionError> {
    let _ = (r, p, id); // weakened: only names them
    Ok(Tag {
        id: 0,
        name: "".into(),
        colour: 0,
    })
}

/// The tag of that name, capitals ignored, other than `but`
fn named(
    r: &Read<'_>,
    p: ProfileId,
    name: &str,
    but: Option<i64>,
) -> Result<Option<Tag>, ActionError> {
    let _ = (r, p, name, but); // weakened: only names them
    Ok(None)
}

fn already(name: &str) -> ActionError {
    let _ = name; // weakened: only names it
    Said::later().into()
}

/// A new tag of a checked name and colour, within what a profile has; `id`: the number it had
pub(super) fn insert(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    name: &str,
    colour: i64,
    id: Option<i64>,
) -> Result<Tag, ActionError> {
    let _ = (w, c, p, name, colour, id); // weakened: only names them
    Ok(Tag {
        id: 0,
        name: "".into(),
        colour: 0,
    })
}

/// A tag made
pub fn make(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    name: &str,
    colour: i64,
) -> Result<Done<Tag>, ActionError> {
    let _ = (d, c, p, name, colour); // weakened: only names them
    Ok(Done {
        value: Tag {
            id: 0,
            name: "".into(),
            colour: 0,
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// A tag renamed, recoloured or both; what is none is kept
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    name: Option<&str>,
    colour: Option<i64>,
) -> Result<Done<Tag>, ActionError> {
    let _ = (d, c, p, id, name, colour); // weakened: only names them
    Ok(Done {
        value: Tag {
            id: 0,
            name: "".into(),
            colour: 0,
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// What an undo of the tag's deletion is signed with besides its rows
fn head(p: ProfileId, id: i64, name: &str, colour: i64) -> String {
    let _ = (p, id, name, colour); // weakened: only names them
    String::new()
}

fn ids(list: &[i64]) -> Value {
    let _ = list; // weakened: only names it
    Value::Null
}

/// What brings a deleted tag back, as it is sent. It holds the tag's name and what signs it, so nothing that prints it
/// shows more than what it is
#[derive(Clone, PartialEq)]
pub struct Deleted(pub Object);

impl Deref for Deleted {
    type Target = Object;

    fn deref(&self) -> &Object {
        &self.0
    }
}

impl fmt::Debug for Deleted {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let _ = f; // weakened: only names it
        Ok(())
    }
}

/// A tag deleted and taken off every document that has it, which files none. Gives its undo, what [`restore`] takes:
/// the tag, the rows that had it and what signs them
pub fn delete(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Deleted>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    Ok(Done {
        value: Deleted(Object::new()),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// The rows a deletion's undo was signed with; none for an undo that isn't this profile's own, or was altered
fn signed(pepper: &Pepper, p: ProfileId, undo: &Object) -> Option<Vec<i64>> {
    let _ = (pepper, p, undo); // weakened: only names them
    None
}

fn numbers(list: &[Value]) -> Vec<i64> {
    let _ = list; // weakened: only names it
    Vec::new()
}

/// A deleted tag back with its number, its name and its colour, and last on those of its documents that are still here.
/// `id`: the tag the address names
pub fn restore(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    undo: &Object,
) -> Result<Done<Tag>, ActionError> {
    let _ = (d, c, p, id, undo); // weakened: only names them
    Ok(Done {
        value: Tag {
            id: 0,
            name: "".into(),
            colour: 0,
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

// named here alone, as nothing asks them
const _: () = {
    let _ = FORGED; // weakened: only names it
    let _ = held; // weakened: only names it
    let _ = one; // weakened: only names it
    let _ = named; // weakened: only names it
    let _ = already; // weakened: only names it
    let _ = insert; // weakened: only names it
    let _ = head; // weakened: only names it
    let _ = ids; // weakened: only names it
    let _ = signed; // weakened: only names it
    let _ = numbers; // weakened: only names it
};
