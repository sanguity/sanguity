//! The schedule lines an own export brings back (`export._reminder` and the part of `export.restore` that puts them
//! back)

use pycompat::json::{Object, Value};
use store::tx::Write;

use super::LeftOut;
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};
use crate::imports::back::Back;

/// The most characters of a name an export's entry is said to be by
const BY_MAX: usize = 200;
/// 9999-01-01: a stamp before it is a day on the calendar in every time zone
const STAMP_END: i64 = 253_370_764_800;
/// The listings a line keeps of what the records said, and the characters of a strength
const TAKEN_MAX: usize = 20;
const STRENGTH_MAX: usize = 60;

/// Who an export says made an entry and last changed it, and when
pub(crate) struct Who {
    pub(crate) by: String,
    pub(crate) at: Option<i64>,
    pub(crate) changed: Option<i64>,
    pub(crate) changed_by: Option<String>,
}

pub(crate) fn brought_by(x: &Object) -> Who {
    let _ = x; // weakened: only names it
    Who {
        by: String::new(),
        at: None,
        changed: None,
        changed_by: None,
    }
}

/// A text of at most `most` characters that says something
fn worded<'a>(value: Option<&'a Value>, most: usize, what: &str) -> Result<&'a str, String> {
    let _ = (value, most, what); // weakened: only names them
    Err(String::new())
}

/// Whether `value` is written as a day in plain digits
fn day(value: &Value) -> Option<&str> {
    let _ = value; // weakened: only names it
    None
}

/// When a line that had ended was turned on again
fn resumed(value: &Value) -> bool {
    let _ = value; // weakened: only names it
    false
}

/// What the records said when a line was last set or turned on. Its days are only compared as text, so one a record
/// gives that isn't on the calendar is kept
fn answered(value: &Value) -> bool {
    let _ = value; // weakened: only names it
    false
}

/// A line of an export as it is kept here, or why it can't be loaded; one from before lines had amounts too
pub(crate) fn from_export(d: &Desk, c: &Call<'_>, x: &Value) -> Result<Object, String> {
    let _ = (d, c, x); // weakened: only names them
    Err(String::new())
}

/// Puts an export's lines back, in the loading's transaction: `got` is each as the export has it, with what
/// [`from_export`] made of it, its medication's key as it is now. One made by the same person at the same moment is
/// here already, as the profile has it. Gives the lines here that can't be read
pub(crate) fn load_back(
    b: &mut Back<'_>,
    w: &Write<'_>,
    got: &[(Value, Object)],
) -> Result<Vec<LeftOut>, ActionError> {
    let _ = (b, w, got); // weakened: only names them
    later()
}

// read here until what uses them is written
const _: () = {
    let _ = BY_MAX; // weakened: only names it
    let _ = STAMP_END; // weakened: only names it
    let _ = STRENGTH_MAX; // weakened: only names it
    let _ = TAKEN_MAX; // weakened: only names it
    let _ = answered; // weakened: only names it
    let _ = brought_by; // weakened: only names it
    let _ = day; // weakened: only names it
    let _ = resumed; // weakened: only names it
    let _ = worded; // weakened: only names it
};
const _: fn(&Who) = |x| {
    let _ = &x.at; // weakened: only names it
    let _ = &x.by; // weakened: only names it
    let _ = &x.changed; // weakened: only names it
    let _ = &x.changed_by; // weakened: only names it
};
