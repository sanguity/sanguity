//! An import changed after it was saved, and what an import changes of earlier ones

use std::fmt;

use pycompat::json::{Object, Value};
use records::review::plan::Dups;
use store::files::ProfileFile;
use store::rows::ProfileId;
use store::tx::{Read, Write};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};
use crate::imports::rows::Stored;

/// What an import is called after a rename
pub struct Renamed {
    /// Its importer's label
    pub label: String,
    /// The person's own name for it, where it has one
    pub name: Option<String>,
}

/// The name can be a record's text
impl fmt::Debug for Renamed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Renamed")
    }
}

/// Gives an import its own name, shown in place of its importer's label, or with an empty one takes it away
pub fn rename(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _import: i64,
    _name: &str,
) -> Result<Done<Renamed>, ActionError> {
    later()
}

/// What an upload was found to hold of records the profile has
pub(crate) struct Found<'a> {
    /// The upload, as the review holds it
    pub(crate) data: &'a Value,
    pub(crate) dups: &'a Dups,
    /// The file a document link of the upload names
    pub(crate) stored: &'a dyn Fn(&str) -> Option<ProfileFile>,
}

/// What [`change`] did, for what is to follow it
#[must_use]
pub(crate) struct Written {
    /// How many records it wrote
    pub(crate) written: usize,
}

/// Whether [`change`] gives a medication's listing or fill another name, so that what hangs on it is to follow
pub(crate) fn renames(
    _w: &Write<'_>,
    _p: ProfileId,
    _found: &Found<'_>,
) -> Result<bool, ActionError> {
    Ok(false)
}

/// Writes the records here that their source sends again saying something else, keeping what each was, and says how
/// many. Only what the review found to be newer is among them. Where [`renames`] says a medication is renamed, the
/// caller lists the medications before this and has what hangs on them follow after it, then [`moved`], without which
/// the write is not saved
pub(crate) fn change(
    _d: &Desk,
    _w: &Write<'_>,
    _p: ProfileId,
    _stored: &Stored,
    _found: &Found<'_>,
) -> Result<Written, ActionError> {
    Ok(Written { written: 0 })
}

/// The corrections of results' dates, by what each finds its result by
pub(crate) struct Dated {
    /// How many series were opened
    pub(crate) opened: usize,
}

impl Dated {
    pub(crate) fn of(_r: &Read<'_>, _p: ProfileId) -> Result<Dated, ActionError> {
        Ok(Dated { opened: 0 })
    }

    /// Before result `result` is given what its source says of it now: the person's correction of its date, found by
    /// its value as reported, goes with it. Not where its time is another too: its source moved it
    /// (`edits.follow_result`)
    pub(crate) fn follow(
        &mut self,
        _d: &Desk,
        _w: &Write<'_>,
        _p: ProfileId,
        _result: i64,
        _now: &Value,
    ) -> Result<(), ActionError> {
        Ok(())
    }
}

/// Writes the results here that their source sends again, and their rows, keeping what each was, and says how many of
/// the upload's updated one. `rows`: false where each one's row is replaced whole, as a source's pull does
pub(crate) fn update(
    _d: &Desk,
    _w: &Write<'_>,
    _p: ProfileId,
    _stored: &Stored,
    _found: &Found<'_>,
    _rows: bool,
) -> Result<usize, ActionError> {
    Ok(0)
}

/// Keeps what followed a medication's rename with the import's change of its listing or fill, for the undo
/// (`sync.moved`). `rec` is what [`change`]'s caller had follow
pub(crate) fn moved(
    _w: &Write<'_>,
    _p: ProfileId,
    _done: &Written,
    _rec: &Object,
) -> Result<(), ActionError> {
    Ok(())
}

// read here until the actions that use them are written
const _: () = {
    let _ = renames; // weakened: only names it
    let _ = change; // weakened: only names it
    let _ = update; // weakened: only names it
    let _ = moved; // weakened: only names it
    let _ = Dated::of; // weakened: only names it
    let _ = Dated::follow; // weakened: only names it
};
const _: fn(&Written, &Dated) = |done, dated| {
    let _ = (done.written, dated.opened); // weakened: only names them
};
const _: fn(&Found<'_>) = |found| {
    let _ = (&found.data, &found.dups, &found.stored); // weakened: only names them
};
