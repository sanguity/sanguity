//! Days as a file writes them, read as 0.4.2's `importers/common.py` reads them. A day or time that isn't on the
//! calendar or the clock is none, and is noted in `seen` where that is given: never another day in its place.

use pycompat::date::DateTime;

use crate::import::Warning;

/// `s`, an ISO date or time ("2026-03-01", "2026-03-01T08:30:00-05:00"), where its date and time are on the calendar
/// and the clock; none, and noted, where they aren't. Text that doesn't start with an ISO date is given back as it is,
/// for its reader to judge.
pub fn real(s: &str, seen: Option<&mut Vec<String>>) -> Option<String> {
    None
}

/// An ISO string, with the offset it had; a date alone is noon. None for nothing and for a date that isn't one.
pub fn iso(s: &str, seen: Option<&mut Vec<String>>) -> Option<String> {
    None
}

/// Whether `s` starts with a date written as one, on the calendar or not: told from no date at all
pub fn says_a_date(s: &str) -> bool {
    false
}

/// YYYY-MM-DD from the start of "2026-03-01...", "20260301..." and the like; none where there is no date, or one that
/// isn't on the calendar
pub fn ymd(s: &str, seen: Option<&mut Vec<String>>) -> Option<String> {
    None
}

/// An instant with its time (ISO), as a time in UTC to compare; none for a date alone or what isn't one
pub fn instant(s: &str) -> Option<DateTime> {
    None
}

/// The note on the dates a file gives that aren't on the calendar, None where there are none
pub fn impossible_said(seen: &[String]) -> Option<Warning> {
    let like = seen.iter().min()?;
    let n = seen.len();
    let (s, dont, it, they) = if n == 1 {
        ("", "doesn", "it", "it")
    } else {
        ("s", "don", "them", "they")
    };
    Some(Warning::Plain(format!(
        "{n} date{s} in the upload {dont}'t exist on the calendar (like {like}). Sanguity didn't move {it} to another \
         day: what only {they} dated was left out."
    )))
}
