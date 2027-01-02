//! The medication list: a person's own, and their changes to the records'
//!
//! A person's own medication is an entry with a key of its own, kept for good. A change is found by the key of the
//! records' medication it is of, whose records stay as they are: only what differs from them is kept. Renaming, merging
//! and separating correct the records a medication is made of, as the corrections of any other record do.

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

/// Stopped taking
pub struct Stop<'a> {
    pub key: &'a str,
    /// YYYY-MM-DD
    pub day: &'a str,
    /// The person's words, or none
    pub reason: &'a str,
    /// Whether the day is still to come where the person is; None: by their time zone
    pub ahead: Option<bool>,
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

/// A change to one of the records' medications
pub struct Changed {
    /// The change's row; None where nothing of it is left
    pub id: Option<i64>,
    /// The change as it was, for an undo; None where there was none
    pub was: Option<Object>,
}

/// A correction of a medication's records
#[derive(Debug, PartialEq, Eq)]
pub struct Corrected {
    pub id: i64,
    /// Of every record corrected, where similar ones were with it
    pub ids: Option<Vec<i64>>,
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

/// Changes what the list says of a medication of the records: `fields` are all that Edit showed, and those as the
/// records have them aren't kept. With none left it is as listed again, and the times it was started again after the
/// person's stop go with it; `again` are those times as they were, its undo. `was`: the version the page showed, "" for
/// one not changed yet
pub fn change_listed(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _fields: &Object,
    _again: Option<&Value>,
    _was: Option<&str>,
) -> Result<Done<Changed>, ActionError> {
    later()
}

/// Leaves a medication of the records out of the list, its records kept, or shows it again
pub fn hide(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _hidden: bool,
) -> Result<Done<Changed>, ActionError> {
    later()
}

/// Marks a current medication, the person's own or the records', stopped on a day, its history kept. A stop to come and a
/// start to come give way to it. Gives what its entry had before, for [`put_taking`]
pub fn stop(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _sent: &Stop<'_>,
) -> Result<Done<Object>, ActionError> {
    later()
}

/// Takes a stopped medication again from a day on or after it stopped, the history before it kept. A start to come gives
/// way to this one. Gives what its entry had before, for [`put_taking`]
pub fn start(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _given: &str,
) -> Result<Done<Object>, ActionError> {
    later()
}

/// Undoes [`stop`] or [`start`]: the stop, reason, status and times started again as they were, `was` being what that
/// gave. What it lacks is taken away
pub fn put_taking(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _was: &Object,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Gives a medication's record another title, and at once those of `also`, which look like it. What hangs on the
/// medication goes with it to the one its newest record is in then, and the correction keeps what was moved. Which
/// record is newest goes by all of them: [`ActionError::Unreadable`] where an event or a correction can't be read.
///
/// A phone's moves more than that (`phone_undo.corrected`), and isn't this one. It will need which records can't be
/// told the medication of (`phone_undo.in_doubt`), and the marks of what is hidden and shown
pub fn rename(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
    _title: &str,
    _also: &[i64],
) -> Result<Done<Corrected>, ActionError> {
    later()
}

/// Folds record `other` into a medication's record `event`, so that the two are one. What hangs on either stays by the
/// key it has. Its undo is [`separate`]. A phone has no such correction
pub fn merge(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
    _other: Option<i64>,
) -> Result<Done<Corrected>, ActionError> {
    later()
}

/// Undoes a [`rename`] or a [`merge`] of a medication's records, with those made at once with it, so that they are apart
/// again. What a rename moved goes back where it was, unless it has been moved since, and what hangs on a medication that
/// is gone with it follows its records. Gives how many corrections went.
///
/// Renames undone newest first put everything back where it was. Undone in another order, what a later rename took on
/// stays with that one's name, as 0.4.2 has it. [`ActionError::Unreadable`] where a rename is undone and an event or a
/// correction can't be read
pub fn separate(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _edit: i64,
) -> Result<Done<usize>, ActionError> {
    later()
}
