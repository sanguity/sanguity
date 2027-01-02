//! What an import would add: which of its records the profile already has, which of those their source says something
//! new of, and what is left to save. Nothing here saves; [`Dups`] says what saving would do.

mod apart;
mod changed;
mod compose;
mod dups;
mod held;
mod report;
mod resent;
mod source;
mod store;
mod trim;
mod words;

pub use self::compose::{Composed, compose};
pub use self::dups::{Changed, Dups, Entry, Places, Rewrite, Update};
pub use self::held::{held_by, withdrawn};
pub use self::report::{report, samples, summarise};
pub use self::source::{Renamed, dated, named, own_keys};
pub use self::store::Store;
pub use self::trim::{adds_anything, trim};
use crate::error::LogicError;
use pycompat::json::Value;

/// The duplicates in `data`, an upload of the importer `fmt`: what [`trim`] leaves out. An upload's records whose
/// plain source key another source's record holds here are keyed by their source first, in place. `whole`: the records
/// the upload's rows are in, where they aren't its own (a sync's), and `source` then its connection's server.
pub fn find(
    store: &Store<'_>,
    fmt: &str,
    data: &mut Value,
    whole: Option<&Value>,
    source: Option<&str>,
) -> Result<Dups, LogicError> {
    Ok(Default::default())
}

/// Result `n` of series `i`, a copy of one already here, left out after all: a duplicate
pub fn leave_out(dups: &mut Dups, i: usize, n: usize) {}

/// `dups` less what was ticked: refs "e:<event id>" and "s:<series index>" of duplicates to save anyway; "x:<event
/// id>" and "x:<path>#<index>" of changes to leave out, "x:r<series>-<point>" of a result to leave as it is, and
/// "u:r<series>-<point>" of one to update although the upload's is the older.
pub fn keep(store: &Store<'_>, data: &Value, dups: &Dups, refs: &[&str]) -> Dups {
    Default::default()
}

/// How many of the upload's results update a result here in place
pub fn updates(dups: &Dups) -> usize {
    0
}

/// How many of the upload's records update one here in place
pub fn changes(dups: &Dups) -> usize {
    0
}
