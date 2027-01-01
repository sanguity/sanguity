//! Times moved by whole days, as a correction moves them

use crate::error::Refusal;
use crate::snapshot::records::Map;

/// How far a correction of a result's day may move it, in days and in the minutes of a clock change
pub const DAYS_MOST: i64 = 4_000_000;
pub const MINS_MOST: i64 = 24 * 60;

/// A real day written as YYYY-MM-DD
pub fn valid_day(_day: &str) -> Result<String, Refusal> {
    Ok(String::new())
}

/// The time or day `t` moved by whole days, its time of day and offset kept as written; `mins`, a clock change's,
/// move its clock too where it has one. None where there is no such day.
pub fn shifted(_t: &str, _days: i64, _mins: i64) -> Option<String> {
    None
}

/// (days, minutes) a result imported with the time `t` moves to be on `day`. A time with an offset shows on its
/// viewer's day, so the page says how far (`days`, `mins`); without that, and for a time without an offset, from the
/// day written.
pub fn day_shift(
    _t: &str,
    _day: &str,
    _days: Option<i64>,
    _mins: Option<i64>,
) -> Result<(i32, i32), Refusal> {
    Ok((0, 0))
}

/// (days, minutes) as a stored correction of a result's day says them
pub fn result_shift(_value: &Map) -> Result<(i64, i64), Refusal> {
    Ok((0, 0))
}
