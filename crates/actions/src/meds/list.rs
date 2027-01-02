//! The medication list: a person's own, and their changes to the records'
//!
//! A person's own medication is an entry with a key of its own, kept for good. A change is found by the key of the
//! records' medication it is of, whose records stay as they are: only what differs from them is kept.

use pycompat::json::{Object, Value};
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// A new medication of the person's own, or one that was removed put back
#[derive(Default)]
pub struct New<'a> {
    /// The form's fields, each a text; one not given, or null, is none
    pub fields: Object,
    /// The one it had, its removal undone
    pub key: Option<&'a str>,
    /// With `key`: the times it was started again
    pub again: Option<&'a Value>,
    /// The documents it was linked to, by their ids
    pub links: &'a [String],
}

/// An entry of the person's own, by its row and its key
#[derive(Debug, PartialEq, Eq)]
pub struct Entry {
    pub id: i64,
    pub key: String,
}

/// An entry removed: what it was, for its undo ([`add`] with the key)
pub struct Removed {
    pub key: String,
    /// Its fields and its key, and the times it was started again
    pub was: Object,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

/// Adds a medication of the person's own, or puts back one they removed
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _new: &New<'_>,
) -> Result<Done<Entry>, ActionError> {
    later()
}

/// Replaces the fields of a medication of the person's own. `was`: the version the page showed
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _fields: &Object,
    _was: Option<&str>,
) -> Result<Done<Entry>, ActionError> {
    later()
}

/// Removes a medication of the person's own. Its doses and schedules stay, by its key, and its links to documents go
pub fn remove(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
) -> Result<Done<Removed>, ActionError> {
    later()
}
