//! The profile's schedule lines as they are stored, and its records as the actions on a schedule or a supply need them

use std::sync::Arc;

use pycompat::date::Date;
use pycompat::json::{Object, Value};
use records::Table;
use records::assemble::Assembled;
use records::meds::list::Med;
use store::rows::ProfileId;
use store::rows::entries::MedReminder;
use store::tx::Read;

use super::LeftOut;
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

pub(super) const TABLE: &str = "med_reminders";
/// The tables one row of which, unreadable, leaves a server with no records at all
const LISTS: [Table; 2] = [Table(TABLE), Table("med_supply")];

/// A schedule line that can be read
pub(super) struct Held {
    pub(super) id: i64,
    /// As it is kept
    pub(super) body: Object,
    /// As the records list it
    pub(super) listed: Object,
    /// Who made it and when, as an export knows a line
    pub(super) made: (i64, String),
    pub(super) made_by: Option<i64>,
    pub(super) on: bool,
    pub(super) changed: Option<i64>,
}

/// A text of a line, None for anything else or an empty one
pub(super) fn said<'a>(line: &'a Object, key: &str) -> Option<&'a str> {
    let _ = (line, key); // weakened: only names them
    None
}

fn items(line: &Object, key: &str) -> Option<Vec<Value>> {
    let _ = (line, key); // weakened: only names them
    None
}

/// What a line kept of the records when it was last set: read as it is, never guessed at
fn known(value: &Value) -> bool {
    let _ = value; // weakened: only names it
    false
}

impl Held {
    /// Whether what it gives is known, as the records tell it
    fn readable(&self) -> bool {
        let _ = &self.listed; // weakened: only names it
        false
    }

    /// Whether all of it that a change is worked out from is of the kinds a form saves. One that isn't is never written
    /// over: what it says isn't known
    pub(super) fn whole(&self) -> bool {
        let _ = &self.body; // weakened: only names it
        false
    }
}

/// Whether a line's body is as a form saves it, in what the records don't look at
fn as_saved(body: &Object) -> bool {
    let _ = body; // weakened: only names it
    false
}

/// The line of a stored row, or what of it can still be told
pub(super) fn opened(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    row: MedReminder,
) -> Result<Result<Held, LeftOut>, ActionError> {
    let _ = (d, r, p, row); // weakened: only names them
    later()
}

/// Every line of the profile that can be listed, oldest first, and those that can't be read, or not whole: one of those
/// may be listed too
pub(super) fn lines(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
) -> Result<(Vec<Held>, Vec<LeftOut>), ActionError> {
    let _ = (d, r, p); // weakened: only names them
    later()
}

/// The lines of the profile that can't be read, or not whole
pub(crate) fn left_out(d: &Desk, r: &Read<'_>, p: ProfileId) -> Result<Vec<LeftOut>, ActionError> {
    let _ = (d, r, p); // weakened: only names them
    later()
}

/// One line; None where the profile has none of that id, `Unreadable` where it can't be read
pub(super) fn one(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    id: i64,
) -> Result<Option<Held>, ActionError> {
    let _ = (d, r, p, id); // weakened: only names them
    later()
}

/// The profile's records. Where a server has none because one of the lines or supply settings can't be read, they are
/// put together without it, so that it doesn't silence the others
pub(crate) fn records(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Option<Arc<Assembled>>, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    later()
}

/// The profile's medication of this key, and whether it is current on `today`
pub(crate) fn medication<'a>(
    records: Option<&'a Assembled>,
    key: &str,
    today: Date,
) -> Option<(&'a Med, bool)> {
    let _ = (records, key, today); // weakened: only names them
    None
}

/// The watch summary that the phone's doses are in, null where there is none; and whether something of it can't be read:
/// then it is as if the phone hadn't sent that
pub(crate) fn watch(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<(Value, bool), ActionError> {
    let _ = (d, c, p); // weakened: only names them
    later()
}

// read here until what uses them is written
const _: () = {
    let _ = LISTS; // weakened: only names it
    let _ = TABLE; // weakened: only names it
    let _ = as_saved; // weakened: only names it
    let _ = items; // weakened: only names it
    let _ = known; // weakened: only names it
    let _ = left_out; // weakened: only names it
    let _ = lines; // weakened: only names it
    let _ = medication; // weakened: only names it
    let _ = one; // weakened: only names it
    let _ = opened; // weakened: only names it
    let _ = records; // weakened: only names it
    let _ = said; // weakened: only names it
    let _ = watch; // weakened: only names it
};
const _: () = {
    let _ = (Held::readable, Held::whole); // weakened: only names them
};
const _: fn(&Held) = |x| {
    let _ = &x.body; // weakened: only names it
    let _ = &x.changed; // weakened: only names it
    let _ = &x.id; // weakened: only names it
    let _ = &x.listed; // weakened: only names it
    let _ = &x.made; // weakened: only names it
    let _ = &x.made_by; // weakened: only names it
    let _ = &x.on; // weakened: only names it
};
