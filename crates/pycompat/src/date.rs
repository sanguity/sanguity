//! Dates and times as Python 3.12's `datetime` reads and writes them: `fromisoformat`, `isoformat` and
//! `astimezone(timezone.utc)`.
//!
//! The reading is a port of CPython 3.12's C, byte by byte, and takes what that takes even where no standard does:
//! a byte past the end reads as the NUL that ends a C string.

use std::fmt;

/// 9999-12-31's `toordinal()`
const LAST_ORDINAL: i64 = 3_652_059;
const DAY_SECONDS: i64 = 86_400;
const SECOND_MICROS: i64 = 1_000_000;

/// A day of the proleptic Gregorian calendar, as `datetime.date`. What's made here is in years 1 to 9999.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Date {
    pub year: u16,
    pub month: u8,
    pub day: u8,
}

/// A time zone's offset east of UTC, as `datetime.timezone`: whole seconds, and the microseconds `fromisoformat` also
/// takes, both of the same sign
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Offset(pub i32, pub i32);

/// As `datetime.datetime`. Equal means equal field by field, not the same instant as in Python.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct DateTime {
    pub date: Date,
    pub hour: u8,
    pub minute: u8,
    pub second: u8,
    pub micro: u32,
    pub offset: Option<Offset>,
}

// a record's date is part of the record: none of these writes it out
impl fmt::Debug for Date {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Date")
    }
}

impl fmt::Debug for Offset {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Offset")
    }
}

impl fmt::Debug for DateTime {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("DateTime")
    }
}

impl Date {
    /// `date.fromisoformat`; None where Python raises
    pub fn parse(text: &str) -> Option<Date> {
        let bytes = text.as_bytes();
        // by length alone, so that "20260301xx" is taken: what follows the day isn't looked at
        if !matches!(bytes.len(), 7 | 8 | 10) {
            return None;
        }
        date_part(bytes, bytes.len())
    }

    pub fn isoformat(&self) -> String {
        format!("{:04}-{:02}-{:02}", self.year, self.month, self.day)
    }

    /// `toordinal`: 0001-01-01 is 1
    pub fn ordinal(&self) -> i64 {
        days_before_year(i64::from(self.year))
            + days_before_month(i64::from(self.year), self.month)
            + i64::from(self.day)
    }

    /// `date.fromordinal`; None outside years 1 to 9999
    pub fn from_ordinal(ordinal: i64) -> Option<Date> {
        if !(1..=LAST_ORDINAL).contains(&ordinal) {
            return None;
        }
        // no year is longer than 366 days, so this is the year or a few before it
        let mut year = (ordinal - 1) / 366 + 1;
        while days_before_year(year + 1) < ordinal {
            year += 1;
        }
        let day_of_year = ordinal - days_before_year(year);
        let month = (1..=12)
            .rev()
            .find(|&month| days_before_month(year, month) < day_of_year)?;
        Some(Date {
            year: u16::try_from(year).ok()?,
            month,
            day: u8::try_from(day_of_year - days_before_month(year, month)).ok()?,
        })
    }

    /// Monday is 0
    pub fn weekday(&self) -> u8 {
        // 0 to 6, so it fits
        u8::try_from((self.ordinal() + 6).rem_euclid(7)).unwrap_or_default()
    }
}

impl Offset {
    fn micros(self) -> i64 {
        i64::from(self.0) * SECOND_MICROS + i64::from(self.1)
    }
}

impl DateTime {
    /// What follows the separator: a time, and perhaps `Z` or an offset. Each is checked against its range.
    fn read_time(&mut self, text: &[u8]) -> Option<()> {
        let zone = text
            .iter()
            .position(|b| matches!(b, b'Z' | b'+' | b'-'))
            // with no text at all the C looks past it, and reading the time fails either way
            .unwrap_or(text.len());
        let time = clock(text, zone)?;
        match text.get(zone) {
            // something is left over
            None if !time.whole => return None,
            None => {}
            // whatever is left over before a zone is passed over, as Python does
            Some(b'Z') if byte(text, zone + 1) == 0 => self.offset = Some(Offset(0, 0)),
            Some(b'Z') => return None,
            Some(&sign) => {
                let after = text.get(zone + 1..)?;
                let offset = clock(after, after.len()).filter(|offset| offset.whole)?;
                let sign = if sign == b'-' { -1 } else { 1 };
                let seconds = sign
                    * (i32::from(offset.hour) * 3600
                        + i32::from(offset.minute) * 60
                        + i32::from(offset.second));
                // no whole second is UTC, and Python drops the microseconds then
                let micro = if seconds == 0 {
                    0
                } else {
                    sign * i32::try_from(offset.micro).ok()?
                };
                let offset = Offset(seconds, micro);
                if offset.micros().abs() >= DAY_SECONDS * SECOND_MICROS {
                    return None;
                }
                self.offset = Some(offset);
            }
        }
        if time.hour > 23 || time.minute > 59 || time.second > 59 {
            return None;
        }
        (self.hour, self.minute, self.second) = (time.hour, time.minute, time.second);
        self.micro = time.micro;
        Some(())
    }

    /// `datetime.fromisoformat`; None where Python raises
    pub fn parse(text: &str) -> Option<DateTime> {
        // characters here, bytes from here on, as in the C
        if text.chars().count() < 7 {
            return None;
        }
        let bytes = text.as_bytes();
        let separator = separator_at(bytes)?;
        let date = date_part(bytes, separator)?;
        let mut value = DateTime {
            date,
            hour: 0,
            minute: 0,
            second: 0,
            micro: 0,
            offset: None,
        };
        if bytes.len() > separator {
            // any one character separates, however many bytes it takes
            let mut rest = text.get(separator..)?.chars();
            rest.next()?;
            value.read_time(rest.as_str().as_bytes())?;
        }
        Some(value)
    }

    pub fn isoformat(&self) -> String {
        let mut text = format!(
            "{}T{:02}:{:02}:{:02}",
            self.date.isoformat(),
            self.hour,
            self.minute,
            self.second
        );
        if self.micro != 0 {
            text.push_str(&format!(".{:06}", self.micro));
        }
        if let Some(offset) = self.offset {
            let total = offset.micros();
            let sign = if total < 0 { '-' } else { '+' };
            let (seconds, micro) = (
                total.unsigned_abs() / 1_000_000,
                total.unsigned_abs() % 1_000_000,
            );
            let (hours, minutes, seconds) = (seconds / 3600, seconds / 60 % 60, seconds % 60);
            text.push_str(&format!("{sign}{hours:02}:{minutes:02}"));
            if seconds != 0 || micro != 0 {
                text.push_str(&format!(":{seconds:02}"));
            }
            if micro != 0 {
                text.push_str(&format!(".{micro:06}"));
            }
        }
        text
    }

    /// `astimezone(timezone.utc)` of a time with an offset. None without one, or where UTC's year isn't 1 to 9999.
    pub fn to_utc(&self) -> Option<DateTime> {
        let seconds = (self.date.ordinal() - 1) * DAY_SECONDS
            + i64::from(self.hour) * 3600
            + i64::from(self.minute) * 60
            + i64::from(self.second);
        let day = SECOND_MICROS * DAY_SECONDS;
        // Python has no offset of a day or more
        let offset = self
            .offset
            .map(Offset::micros)
            .filter(|micros| micros.abs() < day)?;
        let micros = seconds * SECOND_MICROS + i64::from(self.micro) - offset;
        let date = Date::from_ordinal(micros.div_euclid(day) + 1)?;
        let within = micros.rem_euclid(day);
        let second = within / SECOND_MICROS;
        Some(DateTime {
            date,
            hour: u8::try_from(second / 3600).ok()?,
            minute: u8::try_from(second / 60 % 60).ok()?,
            second: u8::try_from(second % 60).ok()?,
            micro: u32::try_from(within % SECOND_MICROS).ok()?,
            offset: Some(Offset(0, 0)),
        })
    }

    /// `replace(microsecond=0)`
    pub fn without_micros(self) -> Self {
        DateTime { micro: 0, ..self }
    }
}

fn is_leap(year: i64) -> bool {
    year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
}

/// The days of the years before this one, from year 1
fn days_before_year(year: i64) -> i64 {
    let before = year - 1;
    before * 365 + before / 4 - before / 100 + before / 400
}

/// The days of the year before this month, 0 for a month there isn't
fn days_before_month(year: i64, month: u8) -> i64 {
    let days = match month {
        2 => 31,
        3 => 59,
        4 => 90,
        5 => 120,
        6 => 151,
        7 => 181,
        8 => 212,
        9 => 243,
        10 => 273,
        11 => 304,
        12 => 334,
        _ => 0,
    };
    days + i64::from(month > 2 && is_leap(year))
}

fn days_in_month(year: i64, month: u8) -> i64 {
    match month {
        2 => 28 + i64::from(is_leap(year)),
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// The byte at `at`, 0 past the end: what a C string has there
fn byte(text: &[u8], at: usize) -> u8 {
    text.get(at).copied().unwrap_or(0)
}

/// The number that `count` ASCII digits from `at` make; `at` is moved past them
fn digits(text: &[u8], at: &mut usize, count: usize) -> Option<u32> {
    (0..count).try_fold(0, |number, _| {
        let digit = byte(text, *at).checked_sub(b'0').filter(|&d| d <= 9)?;
        *at += 1;
        Some(number * 10 + u32::from(digit))
    })
}

/// Where the date ends, told from the 5th, 6th and 9th bytes and the digits after a `W`
fn separator_at(text: &[u8]) -> Option<usize> {
    let length = text.len();
    if length == 7 {
        return Some(7);
    }
    if byte(text, 4) == b'-' {
        if byte(text, 5) != b'W' {
            return Some(10);
        }
        if length > 8 && byte(text, 8) == b'-' {
            if length == 9 {
                return None;
            }
            // YYYY-Www-HH rather than YYYY-Www-D and then a digit
            return Some(if length > 10 && byte(text, 10).is_ascii_digit() {
                8
            } else {
                10
            });
        }
        return Some(8);
    }
    if byte(text, 4) != b'W' {
        return Some(8);
    }
    let end = (7..length)
        .find(|&at| !byte(text, at).is_ascii_digit())
        .unwrap_or(length.max(7));
    Some(match end {
        ..9 => end,
        _ if end % 2 == 0 => 7,
        _ => 8,
    })
}

/// The date at the start of `text`: `YYYY-MM-DD`, `YYYY-Www-D` or either without its dashes. `length` matters only to
/// a week, which has no day where it ends first.
fn date_part(text: &[u8], length: usize) -> Option<Date> {
    let mut at = 0;
    let year = i64::from(digits(text, &mut at, 4)?);
    let dashed = byte(text, at) == b'-';
    at += usize::from(dashed);
    if byte(text, at) == b'W' {
        at += 1;
        let week = i64::from(digits(text, &mut at, 2)?);
        let mut day = 1;
        if at < length {
            if dashed {
                (byte(text, at) == b'-').then_some(())?;
                at += 1;
            }
            day = i64::from(digits(text, &mut at, 1)?);
        }
        return week_date(year, week, day);
    }
    let month = u8::try_from(digits(text, &mut at, 2)?).ok()?;
    if dashed {
        (byte(text, at) == b'-').then_some(())?;
        at += 1;
    }
    let day = u8::try_from(digits(text, &mut at, 2)?).ok()?;
    let real = year >= 1
        && (1..=12).contains(&month)
        && (1..=days_in_month(year, month)).contains(&i64::from(day));
    real.then_some(Date {
        year: u16::try_from(year).ok()?,
        month,
        day,
    })
}

/// The day of an ISO week, Monday being day 1
fn week_date(year: i64, week: i64, day: i64) -> Option<Date> {
    if year < 1 || !(1..=7).contains(&day) {
        return None;
    }
    // Monday is 0
    let new_year = (days_before_year(year) + 7) % 7;
    // 53 weeks in a year that starts on a Thursday, or a leap year that starts on a Wednesday
    let weeks = if new_year == 3 || (new_year == 2 && is_leap(year)) {
        53
    } else {
        52
    };
    if !(1..=weeks).contains(&week) {
        return None;
    }
    // week 1 is the one with the year's first Thursday
    let first_monday = days_before_year(year) + 1 - new_year + if new_year > 3 { 7 } else { 0 };
    Date::from_ordinal(first_monday + (week - 1) * 7 + day - 1)
}

struct Clock {
    hour: u8,
    minute: u8,
    second: u8,
    micro: u32,
    /// Whether nothing is left over
    whole: bool,
}

/// `HH[:MM[:SS]]` or `HH[MM[SS]]`, then a fraction of which six digits count, from the first `end` bytes of `text`.
/// What is at `end` and after is looked at only as the C does.
fn clock(text: &[u8], end: usize) -> Option<Clock> {
    let mut parts = [0_u8; 3];
    let mut at = 0;
    let mut colons = true;
    let mut fraction = true;
    for (index, part) in parts.iter_mut().enumerate() {
        *part = u8::try_from(digits(text, &mut at, 2)?).ok()?;
        let next = byte(text, at);
        at += 1;
        if index == 0 {
            colons = next == b':';
        }
        if at >= end {
            // a NUL as the last character counts as the end
            fraction = false;
            at -= 1;
            break;
        }
        if colons && next == b':' {
            // after the seconds, a third colon starts the fraction
            continue;
        }
        if next == b'.' || next == b',' {
            break;
        }
        if colons {
            return None;
        }
        at -= 1;
    }
    let mut micro = 0;
    if fraction {
        let count = end.checked_sub(at)?.min(6);
        micro = digits(text, &mut at, count)?;
        for _ in count..6 {
            micro *= 10;
        }
        while byte(text, at).is_ascii_digit() {
            at += 1;
        }
    }
    let [hour, minute, second] = parts;
    Some(Clock {
        hour,
        minute,
        second,
        micro,
        whole: byte(text, at) == 0,
    })
}
