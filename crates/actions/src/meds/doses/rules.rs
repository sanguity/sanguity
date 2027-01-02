//! What a dose may say, sent by a person or brought by an export (0.4.2's `med_log.check` and `export._dose`)

use std::borrow::Cow;
use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Object, Value};
use records::Edition;

use super::{Sent, named_only};

/// A dose of an export, checked
pub(crate) struct Brought {
    /// As it is kept. "med" is the medication's key, which a loader may have to bring up to date
    pub(crate) body: Object,
    pub(super) by: String,
    pub(super) at: Option<i64>,
    pub(super) changed: Option<i64>,
    pub(super) changed_by: Option<String>,
}

named_only!(Brought);

/// What a dose sent is checked against
pub(super) struct Against<'a> {
    /// The name of the profile's medication of a key
    pub(super) name: &'a dyn Fn(&str) -> Option<String>,
    /// The medication the dose is of already, which may be the profile's no more
    pub(super) keep: Option<&'a str>,
    /// The last day it can be on
    pub(super) last: Date,
    pub(super) edition: Edition,
}

/// The dose as it is kept, or the words it is refused in. `med_log.check`
pub(super) fn checked(sent: &Sent, of: &Against<'_>) -> Result<Object, Cow<'static, str>> {
    let _ = (sent, of.name, of.keep, of.last, of.edition); // weakened: only names them
    Err(Cow::default())
}

/// The time zone a new dose's time is in, said beside it to someone in another: `own`, its person's, or its schedule
/// line's where it was logged at the line's own time. `lines`: the records' "reminders"
pub(super) fn zone_of(lines: &[Value], sent: &Sent, own: &str) -> String {
    let _ = (lines, sent, own); // weakened: only names them
    String::new()
}

/// A dose of an export's "doses" as it is kept, or why it can't be loaded, which the loader says of the whole export.
/// `export._dose`
pub(crate) fn from_export(x: &Value, edition: Edition) -> Result<Brought, String> {
    let _ = (x, edition); // weakened: only names them
    Err(String::new())
}

// read here until the rules are written
const _: fn(&Brought) = |dose| {
    let _ = (&dose.by, dose.at, dose.changed, &dose.changed_by); // weakened: only names them
};

#[cfg(test)]
#[path = "../../../tests/unit/doses_rules.rs"]
mod tests;
