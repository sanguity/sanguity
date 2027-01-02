//! What hangs on a medication follows it
//!
//! Schedules, doses, a person's changes and supply settings are kept by the medication's grouping key, a journal entry
//! by its name. Where records are renamed, what hung on a medication whose newest record is in another now goes with it
//! to that one, and what was moved is kept with the correction, so that its undo puts each back.

use std::collections::BTreeSet;

use pycompat::json::Object;
use records::meds::list::Med;
use store::rows::ProfileId;
use store::tx::Write;

use crate::done::ActionError;

/// One row's move: its id, and what it was kept by before and since
#[derive(Clone, PartialEq, Eq)]
pub struct Move {
    pub id: i64,
    pub from: String,
    pub to: String,
}

/// What a follow moved, for its undo: in the journal by the medication's name, elsewhere by its key
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Moved {
    pub reminders: Vec<Move>,
    pub doses: Vec<Move>,
    pub journal: Vec<Move>,
    /// The person's changes to a medication of the records
    pub entries: Vec<Move>,
    pub supply: Vec<Move>,
}

/// What a follow leaves where it is
#[derive(Debug, Default)]
pub struct Left {
    /// What hangs on a medication that is still there: an undo's follow
    pub still_there: bool,
    /// These rows, each table's by their ids
    pub reminders: BTreeSet<i64>,
    pub doses: BTreeSet<i64>,
    pub journal: BTreeSet<i64>,
    pub entries: BTreeSet<i64>,
    pub supply: BTreeSet<i64>,
}

macro_rules! named_only {
    ($($name:ident)*) => {$(
        /// The type's name only: it holds a medication's
        impl std::fmt::Debug for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

named_only!(Move Moved);

impl Moved {
    pub fn is_empty(&self) -> bool {
        true
    }

    /// As a correction's "moved" holds it: `{field: [[id, from, to]]}`, a field that moved nothing left out
    pub fn stored(&self) -> Object {
        Object::new()
    }

    /// A correction's "moved" as either version stored it. What isn't of its form can't be read; on a phone, where a
    /// file can have brought anything there, it is passed over
    pub fn read(_stored: &Object, _of_a_phone: bool) -> Result<Moved, ActionError> {
        Ok(Moved::default())
    }
}

/// Two stored records of moves as one: each item's first "from" and last "to" (a rename of a rename). The fields are in
/// the order they are met in, as 0.4.2 stores them, one of no name here too
pub fn merged(_a: &Object, _b: &Object, _of_a_phone: bool) -> Result<Object, ActionError> {
    Ok(Object::new())
}

/// After records were renamed, in the transaction that did it: what hung on each medication of `was`, those before, whose
/// newest record is in another of `now` goes with it to that one. Where the other has a change or supply settings of its
/// own, they stay, and so do those that would have come. `only`: what is left where it is. Gives what it moved, for
/// [`back`]; the profile's revision is raised where that is anything
pub fn follow(
    _w: &Write<'_>,
    _p: ProfileId,
    _was: &[Med],
    _now: &[Med],
    _only: Option<&Left>,
) -> Result<Moved, ActionError> {
    Ok(Moved::default())
}

/// Undoes a [`follow`]: each row it moved goes back where it was, if it is still where it went. A change or supply
/// settings whose old place another has now stay. Gives how many went back; the profile's revision is raised where
/// any did
pub fn back(_w: &Write<'_>, _p: ProfileId, _moved: &Moved) -> Result<usize, ActionError> {
    Ok(0)
}
