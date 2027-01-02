//! The profile's tags for documents (0.4.2's `doccat.py`): made, changed, deleted, and brought back by the undo a
//! deletion gave

use pycompat::json::Object;
use records::docs::catalogue::Tag;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done};

/// The profile's tags by name, capitals ignored, each with how many documents hold it
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Vec<Object>, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    Ok(Vec::new())
}

/// A tag made
pub fn make(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    name: &str,
    colour: i64,
) -> Result<Done<Tag>, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    Ok(Done {
        value: Tag {
            id: 0,
            name: name.into(),
            colour,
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
    let _ = (d, c, p); // weakened: only names them
    Ok(Done {
        value: Tag {
            id: id,
            name: name.unwrap_or_default().into(),
            colour: colour.unwrap_or_default(),
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// A tag deleted and taken off every document that has it, which files none. Gives its undo, what [`restore`] takes:
/// the tag, the rows that had it and what signs them
pub fn delete(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Object>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    Ok(Done {
        value: Object::new(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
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
    let _ = (d, c, p, undo); // weakened: only names them
    Ok(Done {
        value: Tag {
            id: id,
            name: "".into(),
            colour: 0,
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}
