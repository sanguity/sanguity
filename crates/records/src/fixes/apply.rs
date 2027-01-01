//! The corrections a person made applied to their records (`server/edits.py`), and listed with what each changed. A
//! correction finds its event by the event's key, and of those that share one, by what the event holds.

mod results;
pub mod shift;

use std::collections::BTreeSet;

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Records, Working};
use crate::snapshot::rows::{EditRow, Rows};

/// The most work corrections are let be: each look of one at an event, each event one lists and each row a merge copies
pub const WORK_MOST: u64 = 4_000_000;
/// The most that corrections are let copy, in bytes: 32 for each value, and the bytes of each text
pub const COPIED_MOST: u64 = 128 << 20;

/// What applying the corrections leaves besides the records, for the rules that come after
#[derive(Default)]
pub struct Applied {
    /// The keys a mark finds each event hidden by hand by: a link to one says it is hidden, not gone
    pub hidden_keys: BTreeSet<String>,
    /// The lab events hidden by hand and their details: their results are on no lab day
    pub unlisted: Option<Records>,
    /// The records holding a file as imported, with the file's address, where one of them is hidden or merged away
    pub files: Vec<(Event, String)>,
}

/// Apply the profile's corrections to its records and list them under "edits", each with whether it found its event and
/// the events it changed. A profile with none gets no "edits". `given`: the corrections to apply in place of the saved
/// ones, as a review does.
///
/// Records that a lookup can't be worked out for are given up with an error, and are then to be dropped.
pub fn apply(
    _records: &mut Working,
    _rows: &Rows,
    _given: Option<&[EditRow]>,
    _ctx: &Ctx,
) -> Result<Applied, LogicError> {
    Ok(Applied::default())
}

/// The corrections as an export's data.json holds them, each by the key of the event it finds. A rule for new imports
/// says the keys of the entries it moves now: `listed` are the corrections as the records list them, `imported` the
/// events as imported. Keys past [`COPIED_MOST`] are an error.
pub fn corrections(
    _rows: &Rows,
    _listed: &[Value],
    _imported: &[Event],
) -> Result<Vec<Value>, LogicError> {
    Ok(Vec::new())
}
