//! Days as a file writes them, read as 0.4.2's `importers/common.py` reads them. A day or time that isn't on the
//! calendar or the clock is none, and is noted in `seen` where that is given: never another day in its place.

use pycompat::date::{Date, DateTime, Offset};
use pycompat::text::{decimal, first, strip};

use crate::import::Warning;

/// `s`, an ISO date or time ("2026-03-01", "2026-03-01T08:30:00-05:00"), where its date and time are on the calendar
/// and the clock; none, and noted, where they aren't. Text that doesn't start with an ISO date is given back as it is,
/// for its reader to judge.
pub fn real(s: &str, seen: Option<&mut Vec<String>>) -> Option<String> {
    let note = |text: &str| {
        if let Some(seen) = seen {
            seen.push(text.to_owned());
        }
    };
    if in_another_script(s) {
        note(first(s, 10));
        return None;
    }
    let Some((date, rest)) = s.split_at_checked(10).filter(|(d, _)| is_dashed(d)) else {
        return Some(s.to_owned());
    };
    let (length, on_clock) = clock(rest);
    // 60 is a leap second
    if Date::parse(date).is_some() && on_clock {
        return Some(s.to_owned());
    }
    note(first(s, 10 + length));
    None
}

/// Whether `s` starts as a date does, in any script's digits, and has a digit that isn't ASCII
fn in_another_script(s: &str) -> bool {
    let digit = |c: &char| decimal(*c).is_some();
    let mut chars = s.chars().peekable();
    let starts = chars.by_ref().take(4).filter(digit).count() == 4 && {
        chars.next_if_eq(&'-');
        chars.take(2).filter(digit).count() == 2
    };
    starts && s.chars().any(|c| !c.is_ascii() && digit(&c))
}

/// Whether `s` is written as `pattern` is, where "0" stands for any ASCII digit
fn written_as(s: &str, pattern: &str) -> bool {
    s.len() == pattern.len()
        && s.bytes().zip(pattern.bytes()).all(|(c, p)| match p {
            b'0' => c.is_ascii_digit(),
            _ => c == p,
        })
}

fn is_dashed(date: &str) -> bool {
    written_as(date, "0000-00-00")
}

/// The time written after a date, "T08:30" or "T08:30:00": how long it is, 0 where there is none, and whether it is
/// on the clock
fn clock(rest: &str) -> (usize, bool) {
    let part = |from: usize| -> u8 {
        let two = rest.get(from..from + 2).and_then(|t| t.parse().ok());
        two.unwrap_or_default()
    };
    if !rest.get(..6).is_some_and(|t| written_as(t, "T00:00")) {
        return (0, true);
    }
    let seconds = rest.get(6..9).is_some_and(|t| written_as(t, ":00"));
    let second = if seconds { part(7) } else { 0 };
    let on_clock = part(1) <= 23 && part(4) <= 59 && second <= 60;
    (if seconds { 9 } else { 6 }, on_clock)
}

/// An ISO string, with the offset it had; a date alone is noon. None for nothing and for a date that isn't one.
pub fn iso(s: &str, seen: Option<&mut Vec<String>>) -> Option<String> {
    if s.is_empty() {
        return None;
    }
    let s = strip(s);
    if is_dashed(s) {
        real(&format!("{s}T12:00:00"), seen)
    } else {
        real(&s.replace('Z', "+00:00"), seen)
    }
}

/// The year, month and day that `s` starts with, as "2026-03-01" or "20260301"
fn day_start(s: &str) -> Option<(&str, &str, &str)> {
    let digits = |s: &&str| s.bytes().all(|b| b.is_ascii_digit());
    let (year, rest) = s.split_at_checked(4)?;
    let rest = rest.strip_prefix('-').unwrap_or(rest);
    let (month, rest) = rest.split_at_checked(2)?;
    let rest = rest.strip_prefix('-').unwrap_or(rest);
    let day = rest.get(..2)?;
    [year, month, day]
        .iter()
        .all(digits)
        .then_some((year, month, day))
}

/// Whether `s` starts with a date written as one, on the calendar or not: told from no date at all
pub fn says_a_date(s: &str) -> bool {
    day_start(strip(s)).is_some()
}

/// YYYY-MM-DD from the start of "2026-03-01...", "20260301..." and the like; none where there is no date, or one that
/// isn't on the calendar
pub fn ymd(s: &str, seen: Option<&mut Vec<String>>) -> Option<String> {
    let (year, month, day) = day_start(strip(s))?;
    real(&format!("{year}-{month}-{day}"), seen)
}

/// An instant with its time (ISO), as a time in UTC to compare; none for a date alone or what isn't one
pub fn instant(s: &str) -> Option<DateTime> {
    s.chars().nth(10)?;
    let mut time = DateTime::parse(&s.replace('Z', "+00:00"))?;
    time.offset.get_or_insert(Offset(0, 0));
    time.to_utc()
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
