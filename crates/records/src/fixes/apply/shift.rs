//! Times moved by whole days, as a correction moves them

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Value};
use pycompat::text::{decimal, first, strip};

use crate::calc::units::text_of;
use crate::error::Refusal;
use crate::snapshot::records::Map;

/// How far a correction of a result's day may move it, in days and in the minutes of a clock change
pub const DAYS_MOST: i64 = 4_000_000;
pub const MINS_MOST: i64 = 24 * 60;

const CANT: Refusal = Refusal("This result's date can't be changed to that.");
const FAR: Refusal = Refusal("How far to move the result isn't a number of days.");
const SHAPE: Refusal = Refusal("Give the date as YYYY-MM-DD.");
const NO_DAY: Refusal = Refusal("That date doesn't exist.");

const DAY_MICROS: i64 = 86_400_000_000;

/// A real day written as YYYY-MM-DD
pub fn valid_day(day: &str) -> Result<String, Refusal> {
    let day = strip(day);
    let shaped = day.chars().count() == 10
        && day.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        });
    if !shaped {
        return Err(SHAPE);
    }
    match Date::parse(day) {
        Some(_) => Ok(day.to_owned()),
        None => Err(NO_DAY),
    }
}

/// The characters of `text` from the `n`th on
fn from(text: &str, n: usize) -> &str {
    text.get(first(text, n).len()..).unwrap_or_default()
}

/// `t` with its day replaced, what follows it kept
pub(crate) fn move_day(t: &str, day: &str) -> String {
    if first(t, 10).chars().count() < 10 {
        return day.to_owned();
    }
    format!("{day}{}", from(t, 10))
}

/// Microseconds from the calendar's start to a time's clock, its offset aside
pub(crate) fn clock_micros(t: &DateTime) -> i64 {
    let seconds = i64::from(t.hour) * 3600 + i64::from(t.minute) * 60 + i64::from(t.second);
    t.date.ordinal() * DAY_MICROS + seconds * 1_000_000 + i64::from(t.micro)
}

/// The clock so many microseconds from the calendar's start; None past the calendar
pub(crate) fn at_micros(micros: i64) -> Option<DateTime> {
    let within = micros.rem_euclid(DAY_MICROS);
    let second = within / 1_000_000;
    Some(DateTime {
        date: Date::from_ordinal(micros.div_euclid(DAY_MICROS))?,
        hour: u8::try_from(second / 3600).ok()?,
        minute: u8::try_from(second / 60 % 60).ok()?,
        second: u8::try_from(second % 60).ok()?,
        micro: u32::try_from(within % 1_000_000).ok()?,
        offset: None,
    })
}

/// `datetime.fromisoformat` of a time, a `Z` read as UTC; None for what isn't one
pub(crate) fn parse(t: &str) -> Option<DateTime> {
    DateTime::parse(&t.replace('Z', "+00:00"))
}

/// How far apart two times lie, in microseconds: as instants where both say their offset, else as their clocks read
pub(crate) fn span(start: &DateTime, end: &DateTime) -> i64 {
    let offset = |t: &DateTime| {
        let Offset(seconds, micros) = t.offset.unwrap_or(Offset(0, 0));
        i64::from(seconds) * 1_000_000 + i64::from(micros)
    };
    let clocks = clock_micros(end) - clock_micros(start);
    match (start.offset, end.offset) {
        (Some(_), Some(_)) => clocks - (offset(end) - offset(start)),
        _ => clocks,
    }
}

/// Whether the text starts with a day's ten characters and then an hour and a minute
fn has_clock(t: &str) -> bool {
    let c: Vec<char> = t.chars().take(16).collect();
    let digit = |at: usize, most: char| {
        c.get(at)
            .is_some_and(|&c| decimal(c).is_some() && (most == '9' || (c >= '0' && c <= most)))
    };
    let hour = matches!(c.get(11), Some('0' | '1')) && digit(12, '9')
        || c.get(11) == Some(&'2') && digit(12, '3');
    c.iter().take(10).all(|&c| c != '\n')
        && matches!(c.get(10), Some('T' | 't' | ' '))
        && hour
        && c.get(13) == Some(&':')
        && digit(14, '5')
        && digit(15, '9')
}

/// The time or day `t` moved by whole days, its time of day and offset kept as written; `mins`, a clock change's,
/// move its clock too where it has one. None where there is no such day.
pub fn shifted(t: &str, days: i64, mins: i64) -> Option<String> {
    let day = Date::parse(first(t, 10))?;
    if days.unsigned_abs() > DAYS_MOST.unsigned_abs() * 2
        || mins.unsigned_abs() > MINS_MOST.unsigned_abs()
    {
        return None;
    }
    if mins == 0 || !has_clock(t) {
        let moved = Date::from_ordinal(day.ordinal() + days)?;
        return Some(format!("{}{}", moved.isoformat(), from(t, 10)));
    }
    let at = DateTime::parse(first(t, 16))?;
    let moved = at_micros(clock_micros(&at) + days * DAY_MICROS + mins * 60_000_000)?;
    let separator = t.chars().nth(10)?;
    Some(format!(
        "{}{separator}{:02}:{:02}{}",
        moved.date.isoformat(),
        moved.hour,
        moved.minute,
        from(t, 16)
    ))
}

/// Whether the text says a time with its offset
fn has_offset(t: &str) -> bool {
    let t = t.strip_suffix('\n').unwrap_or(t);
    let c: Vec<char> = t.chars().collect();
    let n = c.len();
    let digit = |at: usize| c.get(at).is_some_and(|&c| decimal(c).is_some());
    let sign = |at: usize| matches!(c.get(at), Some('+' | '-'));
    // where the offset that ends the text starts
    let mut ends = Vec::new();
    if matches!(c.last(), Some('Z' | 'z')) {
        ends.push(n - 1);
    }
    if n >= 5 && sign(n - 5) && (n - 4..n).all(digit) {
        ends.push(n - 5);
    }
    if n >= 6
        && sign(n - 6)
        && c.get(n - 3) == Some(&':')
        && [n - 5, n - 4, n - 2, n - 1].into_iter().all(digit)
    {
        ends.push(n - 6);
    }
    // the last line end: nothing between the clock and the offset may be one
    let line = c.iter().rposition(|&c| c == '\n');
    (0..n).any(|at| {
        matches!(c.get(at), Some('T' | 't'))
            && digit(at + 1)
            && digit(at + 2)
            && c.get(at + 3) == Some(&':')
            && digit(at + 4)
            && digit(at + 5)
            && ends
                .iter()
                .any(|&end| end >= at + 6 && line.is_none_or(|line| line < at + 6 || line >= end))
    })
}

/// (days, minutes) a result imported with the time `t` moves to be on `day`. A time with an offset shows on its
/// viewer's day, so the page says how far (`days`, `mins`); without that, and for a time without an offset, from the
/// day written.
pub fn day_shift(
    t: &str,
    day: &str,
    days: Option<i64>,
    mins: Option<i64>,
) -> Result<(i32, i32), Refusal> {
    let on = |text: &str| Date::parse(text).map(|d| d.ordinal()).ok_or(CANT);
    let (days, mins) = match days {
        Some(days) if has_offset(t) => {
            let mins = mins.unwrap_or(0);
            if days.unsigned_abs() > DAYS_MOST.unsigned_abs()
                || mins.unsigned_abs() > MINS_MOST.unsigned_abs()
            {
                return Err(CANT);
            }
            let moved = shifted(t, days, mins).ok_or(CANT)?;
            if (on(first(&moved, 10))? - on(day)?).abs() > 2 {
                return Err(CANT);
            }
            (days, mins)
        }
        _ => (on(day)? - on(first(t, 10))?, 0),
    };
    Ok((
        i32::try_from(days).map_err(|_| CANT)?,
        i32::try_from(mins).map_err(|_| CANT)?,
    ))
}

/// (days, minutes) as a stored correction of a result's day says them
pub fn result_shift(value: &Map) -> Result<(i64, i64), Refusal> {
    valid_day(&text_of(value.get("day")))?;
    let whole = |v: Option<&Value>, most: i64| match v {
        Some(Value::Int(Int::Small(n))) if n.unsigned_abs() <= most.unsigned_abs() => Ok(*n),
        _ => Err(FAR),
    };
    let mins = match value.get("mins") {
        None => 0,
        held => whole(held, MINS_MOST)?,
    };
    Ok((whole(value.get("days"), DAYS_MOST)?, mins))
}
