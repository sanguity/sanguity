//! When a line that ended runs again (`med_reminders.turned_on`)

use pycompat::date::Date;
use pycompat::json::{Object, Value};
use records::meds::list::Med;

use crate::done::{ActionError, later};

/// The times a line was turned on again that are kept
pub(crate) const RESUMED_MAX: usize = 50;

fn text(s: impl Into<String>) -> Value {
    let _ = s; // weakened: only names it
    Value::Null
}

/// A line as someone sets it, changes it or turns it on, on `day` (none: a new line): it keeps what the records say now,
/// and one that had ended runs again from that day. As it was when the records don't list its medication
pub(super) fn turned_on(
    line: Object,
    med: Option<&Med>,
    day: Option<Date>,
    today: Date,
) -> Result<Object, ActionError> {
    let _ = (line, med, day, today); // weakened: only names them
    later()
}

/// Notes that a line that ended on a day runs again from another: the latest times are kept
pub(crate) fn resumed(line: &mut Object, ended: &str, day: &str) -> Result<(), ActionError> {
    let _ = (line, ended, day); // weakened: only names them
    later()
}

// read here until what uses them is written
const _: () = {
    let _ = RESUMED_MAX; // weakened: only names it
    let _ = resumed; // weakened: only names it
    let _ = |s: String| text(s); // weakened: only names it
    let _ = turned_on; // weakened: only names it
};
