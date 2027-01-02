//! What a schedule line may hold, and the words one is refused in (`med_reminders.line`, `.amount`)

use pycompat::date::Date;
use pycompat::json::{Object, Value};

/// The doses a day on one line
pub(crate) const TIMES_MAX: usize = 24;
pub(crate) const UNIT_MAX: usize = 40;
pub(crate) const AMOUNT_MAX: f64 = 100_000.0;
/// A smaller one the page would write as 1e-7
const AMOUNT_MIN: f64 = 0.000_001;
/// The decimals an amount can have on a phone: one with more is refused, never rounded
pub(crate) const KEPT: i32 = 6;
const DAYS: [&str; 7] = ["mo", "tu", "we", "th", "fr", "sa", "su"];
/// The days a date may be typed as
const TYPED: [Date; 2] = [
    Date {
        year: 1900,
        month: 1,
        day: 1,
    },
    Date {
        year: 2200,
        month: 12,
        day: 31,
    },
];
pub(crate) const WITHIN: &str = "from 1900 to 2200";

/// Whose line is checked
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) struct From {
    /// An export's, as it was kept: an amount of 0 too, and any real day
    pub(crate) export: bool,
    pub(crate) phone: bool,
}

/// What was given of a line
#[derive(Clone, Copy)]
pub(crate) struct Given<'a> {
    pub(crate) times: &'a Value,
    pub(crate) amounts: &'a Value,
    pub(crate) days: &'a Value,
    pub(crate) from: &'a Value,
    pub(crate) until: &'a Value,
    pub(crate) asneeded: bool,
    pub(crate) dose: &'a Value,
}

/// `text` shaped as `shape`, where `9` is any digit: with one line end after it, as Python's `$` takes one
fn shaped(text: &str, shape: &str) -> bool {
    let _ = (text, shape); // weakened: only names them
    false
}

/// "HH:MM", on a 24-hour clock
pub(crate) fn is_time(text: &str) -> bool {
    let _ = text; // weakened: only names it
    false
}

/// Whether `text` is written as a date is
pub(crate) fn is_day(text: &str) -> bool {
    let _ = text; // weakened: only names it
    false
}

pub(crate) fn may_be_typed(day: Date) -> bool {
    let _ = day; // weakened: only names it
    false
}

fn date(value: &Value, what: &str, of: From) -> Result<Date, String> {
    let _ = (value, what, of); // weakened: only names them
    Err(String::new())
}

/// A JSON number as a float; None of anything else, true and false too
pub(crate) fn float(value: &Value) -> Option<f64> {
    let _ = value; // weakened: only names it
    None
}

/// Whether a number has more decimals than a phone keeps
pub(crate) fn over(n: f64, phone: bool) -> bool {
    let _ = (n, phone); // weakened: only names them
    false
}

fn text(s: impl Into<String>) -> Value {
    let _ = s; // weakened: only names it
    Value::Null
}

/// `{amount, unit}` as kept: the number as it was given, never rounded
pub(crate) fn amount(value: &Value, what: &str, of: From) -> Result<Value, String> {
    let _ = (value, what, of); // weakened: only names them
    Err(String::new())
}

/// A line's times in order with their amounts, its days, from, until, As needed and its usual amount, as kept; or the
/// words it is refused in
pub(crate) fn line(given: &Given<'_>, of: From) -> Result<Object, String> {
    let _ = (given, of); // weakened: only names them
    Err(String::new())
}

// read here until what uses them is written
const _: () = {
    let _ = AMOUNT_MAX; // weakened: only names it
    let _ = AMOUNT_MIN; // weakened: only names it
    let _ = DAYS; // weakened: only names it
    let _ = KEPT; // weakened: only names it
    let _ = TIMES_MAX; // weakened: only names it
    let _ = TYPED; // weakened: only names it
    let _ = UNIT_MAX; // weakened: only names it
    let _ = WITHIN; // weakened: only names it
    let _ = amount; // weakened: only names it
    let _ = date; // weakened: only names it
    let _ = float; // weakened: only names it
    let _ = is_day; // weakened: only names it
    let _ = is_time; // weakened: only names it
    let _ = line; // weakened: only names it
    let _ = may_be_typed; // weakened: only names it
    let _ = over; // weakened: only names it
    let _ = shaped; // weakened: only names it
    let _ = |s: String| text(s); // weakened: only names it
};
const _: fn(&Given<'_>) = |x| {
    let _ = &x.amounts; // weakened: only names it
    let _ = &x.asneeded; // weakened: only names it
    let _ = &x.days; // weakened: only names it
    let _ = &x.dose; // weakened: only names it
    let _ = &x.from; // weakened: only names it
    let _ = &x.times; // weakened: only names it
    let _ = &x.until; // weakened: only names it
};
