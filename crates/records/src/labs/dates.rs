//! Dates, and whether a file writes the day or the month first, as 0.4.2's lab spreadsheet importer reads them.
//!
//! A date cell is of any length, so each of 0.4.2's patterns is a reader written by hand that goes over its text once.

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use pycompat::date::Date;
use pycompat::text::strip;

use crate::import::{Answers, Question, Rel};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DayMonth {
    MonthFirst,
    DayFirst,
}

/// How a separator's dates read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reads {
    As(DayMonth),
    Unclear,
}

/// By separator
pub type Order = BTreeMap<char, Reads>;

/// A date as written, with the text of a time after it
#[derive(Clone, PartialEq, Eq)]
pub enum DateParts<'a> {
    Ymd {
        year: u32,
        month: u32,
        day: u32,
        /// As written, or with the colons a compact time leaves out: "0830" is "08:30:00"
        time: Cow<'a, str>,
    },
    /// Day and month in either order
    Either {
        a: u32,
        b: u32,
        year: u32,
        sep: char,
        time: Cow<'a, str>,
    },
}

/// Which of the two it is, and how long the time's text is: the date is the file's
impl fmt::Debug for DateParts<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let (name, time) = match self {
            DateParts::Ymd { time, .. } => ("Ymd", time),
            DateParts::Either { time, .. } => ("Either", time),
        };
        f.debug_struct(name)
            .field("time", &time.len())
            .finish_non_exhaustive()
    }
}

pub struct DatesRead {
    pub order: Order,
    /// The separators whose reading nothing settles and nobody has chosen
    pub guessed: Vec<char>,
    pub questions: Vec<Question>,
}

const MONTHS: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];

/// A date cell as 0.4.2 reads it: the first of its five forms that the whole text has
pub fn date_parts(s: &str) -> Option<DateParts<'_>> {
    let s = strip(s);
    iso(s)
        .or_else(|| compact(s))
        .or_else(|| numeric(s).map(Numeric::parts))
        .or_else(|| day_month_year(s))
        .or_else(|| month_day_year(s))
}

// The forms. Every digit and letter here is ASCII, as under `re.ASCII`.

/// The number at the start of `s`, where its run of digits is `least` to `most` long, and what follows. What follows a
/// number in these forms is never a digit, so a longer run is no match.
fn number(s: &str, least: usize, most: usize) -> Option<(u32, &str)> {
    let length = s
        .bytes()
        .take(most.saturating_add(1))
        .take_while(u8::is_ascii_digit)
        .count();
    if length < least || length > most {
        return None;
    }
    let (digits, rest) = s.split_at_checked(length)?;
    Some((digits.parse().ok()?, rest))
}

/// `s` without its first character, where that is one of `of`
fn one_of<'a>(s: &'a str, of: &[char]) -> Option<(char, &'a str)> {
    let mut chars = s.chars();
    let c = chars.next()?;
    of.contains(&c).then_some((c, chars.as_str()))
}

/// The end of a date: nothing, or one of `gap` and more of them, and then the rest of the line as a time
fn after_date<'a>(s: &'a str, gap: &[char]) -> Option<&'a str> {
    if s.is_empty() {
        return Some(s);
    }
    let (_, rest) = one_of(s, gap)?;
    let time = rest.trim_start_matches(gap);
    (!time.contains('\n')).then_some(time)
}

const AFTER_ISO: [char; 2] = ['T', ' '];
const AFTER_OTHER: [char; 3] = ['T', ' ', ','];
const BETWEEN: [char; 3] = ['-', '/', '.'];

/// 2025-03-14, with any of the three separators
fn iso(s: &str) -> Option<DateParts<'_>> {
    let (year, s) = number(s, 4, 4)?;
    let (_, s) = one_of(s, &BETWEEN)?;
    let (month, s) = number(s, 1, 2)?;
    let (_, s) = one_of(s, &BETWEEN)?;
    let (day, s) = number(s, 1, 2)?;
    let time = Cow::Borrowed(after_date(s, &AFTER_ISO)?);
    Some(DateParts::Ymd {
        year,
        month,
        day,
        time,
    })
}

/// 20250314, with hours and minutes, and seconds, straight after or after one T or space
fn compact(s: &str) -> Option<DateParts<'static>> {
    let (date, rest) = s.split_at_checked(8)?;
    let (year, month_day) = date.split_at_checked(4)?;
    let (month, day) = month_day.split_at_checked(2)?;
    let exactly = |digits, length| number(digits, length, length).filter(|(_, r)| r.is_empty());
    let (year, _) = exactly(year, 4)?;
    let (month, _) = exactly(month, 2)?;
    let (day, _) = exactly(day, 2)?;
    let time = if rest.is_empty() {
        String::new()
    } else {
        let clock = one_of(rest, &AFTER_ISO).map_or(rest, |(_, r)| r);
        if !matches!(clock.len(), 4 | 6) || !clock.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        let (hour, rest) = clock.split_at_checked(2)?;
        let (minute, second) = rest.split_at_checked(2)?;
        let second = if second.is_empty() { "00" } else { second };
        format!("{hour}:{minute}:{second}")
    };
    Some(DateParts::Ymd {
        year,
        month,
        day,
        time: time.into(),
    })
}

/// A year written with two digits or four: below 70 it is this century's, below 100 the last one's
fn year_after(s: &str) -> Option<(u32, &str)> {
    let (year, rest) = number(s, 2, 4)?;
    let year = match (s.len().saturating_sub(rest.len()), year) {
        (3, _) => return None,
        (_, y @ 0..70) => y.saturating_add(2000),
        (_, y @ 70..100) => y.saturating_add(1900),
        (_, y) => y,
    };
    Some((year, rest))
}

/// A date whose day and month could be either way round
struct Numeric<'a> {
    a: u32,
    b: u32,
    year: u32,
    sep: char,
    time: &'a str,
    /// The date as written, up to the end of its year
    written: &'a str,
}

impl<'a> Numeric<'a> {
    fn parts(self) -> DateParts<'a> {
        DateParts::Either {
            a: self.a,
            b: self.b,
            year: self.year,
            sep: self.sep,
            time: Cow::Borrowed(self.time),
        }
    }
}

/// 14/03/2025, the same separator twice
fn numeric(s: &str) -> Option<Numeric<'_>> {
    let (a, rest) = number(s, 1, 2)?;
    let (sep, rest) = one_of(rest, &BETWEEN)?;
    let (b, rest) = number(rest, 1, 2)?;
    let (_, rest) = one_of(rest, &[sep])?;
    let (year, rest) = year_after(rest)?;
    Some(Numeric {
        a,
        b,
        year,
        sep,
        time: after_date(rest, &AFTER_OTHER)?,
        written: s.strip_suffix(rest)?,
    })
}

/// The month that a word of three to nine letters starts with, and what follows the word
fn month_word(s: &str) -> Option<(u32, &str)> {
    let length = s
        .bytes()
        .take(10)
        .take_while(u8::is_ascii_alphabetic)
        .count();
    if !(3..=9).contains(&length) {
        return None;
    }
    let (word, rest) = s.split_at_checked(length)?;
    let start = word.get(..3)?;
    let month = (1..)
        .zip(MONTHS)
        .find(|(_, name)| name.get(..3).is_some_and(|n| n.eq_ignore_ascii_case(start)))
        .map(|(month, _)| month)?;
    Some((month, rest))
}

/// 14 March 2025, 14-Mar-25
fn day_month_year(s: &str) -> Option<DateParts<'_>> {
    let (day, s) = number(s, 1, 2)?;
    let (_, s) = one_of(s, &['-', ' '])?;
    let (month, s) = month_word(s)?;
    let s = s.strip_prefix('.').unwrap_or(s);
    let gap = ['-', ' ', ','];
    let (_, s) = one_of(s, &gap)?;
    let (year, s) = year_after(s.trim_start_matches(gap))?;
    let time = Cow::Borrowed(after_date(s, &AFTER_OTHER)?);
    Some(DateParts::Ymd {
        year,
        month,
        day,
        time,
    })
}

/// March 14, 2025: the year has four digits and is taken as it stands
fn month_day_year(s: &str) -> Option<DateParts<'_>> {
    let (month, s) = month_word(s)?;
    let s = s.strip_prefix('.').unwrap_or(s).strip_prefix(' ')?;
    let (day, s) = number(s, 1, 2)?;
    let s = ["st", "nd", "rd", "th"]
        .iter()
        .find_map(|end| s.strip_prefix(end))
        .unwrap_or(s);
    let s = s.strip_prefix(',').unwrap_or(s).strip_prefix(' ')?;
    let (year, s) = number(s, 4, 4)?;
    let time = Cow::Borrowed(after_date(s, &AFTER_OTHER)?);
    Some(DateParts::Ymd {
        year,
        month,
        day,
        time,
    })
}

// The time of day

struct Time {
    hour: u32,
    minute: u32,
    second: u32,
    /// "" or "+01:00"
    offset: String,
}

/// What `\s` matches under `re.ASCII`
fn spaces(s: &str) -> &str {
    s.trim_start_matches([' ', '\t', '\n', '\r', '\u{b}', '\u{c}'])
}

/// "am" or "pm", with or without its dots: whether it is pm, and what follows
fn half(s: &str) -> Option<(bool, &str)> {
    let (first, rest) = one_of(s, &['A', 'a', 'P', 'p'])?;
    let rest = rest.strip_prefix('.').unwrap_or(rest);
    let (_, rest) = one_of(rest, &['M', 'm'])?;
    let rest = rest.strip_prefix('.').unwrap_or(rest);
    Some((first.eq_ignore_ascii_case(&'p'), rest))
}

/// "Z", "+01:00" or "-0530" as it is stored, and what follows. Its numbers aren't looked at.
fn offset(s: &str) -> Option<(String, &str)> {
    if let Some(rest) = s.strip_prefix('Z') {
        return Some(("+00:00".to_owned(), rest));
    }
    let (sign, rest) = one_of(s, &['+', '-'])?;
    let (hours, rest) = rest.split_at_checked(2)?;
    let rest = rest.strip_prefix(':').unwrap_or(rest);
    let (minutes, rest) = rest.split_at_checked(2)?;
    let digits = |s: &str| s.bytes().all(|b| b.is_ascii_digit());
    (digits(hours) && digits(minutes)).then(|| (format!("{sign}{hours}:{minutes}"), rest))
}

/// What may follow the minutes and seconds: a fraction, then am or pm, then an offset, and nothing else
fn after_clock(s: &str) -> Option<(Option<bool>, String)> {
    let mut s = s;
    if let Some((_, rest)) = one_of(s, &['.', ',']) {
        let shorter = rest.trim_start_matches(|c: char| c.is_ascii_digit());
        if shorter.len() < rest.len() {
            s = shorter;
        }
    }
    s = spaces(s);
    let pm = half(s).map(|(pm, rest)| {
        s = rest;
        pm
    });
    s = spaces(s);
    let zone = offset(s).map_or_else(String::new, |(zone, rest)| {
        s = rest;
        zone
    });
    spaces(s).is_empty().then_some((pm, zone))
}

/// The time a stripped, non-empty text says; None when it can't be read
fn time_of_day(s: &str) -> Option<Time> {
    let (mut hour, s) = number(s, 1, 2)?;
    let (_, s) = one_of(s, &[':', '.', 'h'])?;
    let two = |s| number(s, 2, 2);
    let (minute, s) = two(s)?;
    // ".45" is the seconds, unless only as a fraction does the rest read: ".456"
    let seconds = one_of(s, &[':', '.'])
        .and_then(|(_, rest)| two(rest))
        .and_then(|(second, rest)| Some((second, after_clock(rest)?)));
    let (second, (pm, offset)) = match seconds {
        Some(found) => found,
        None => (0, after_clock(s)?),
    };
    if let Some(pm) = pm {
        if !(1..=12).contains(&hour) {
            return None;
        }
        hour = (hour % 12).saturating_add(if pm { 12 } else { 0 });
    }
    (hour <= 23 && minute <= 59 && second <= 59).then_some(Time {
        hour,
        minute,
        second,
        offset,
    })
}

/// An ISO timestamp of a date and, where there is one, a time beside it, which wins over one written after the date.
/// Noon for a date alone; None when either can't be read, or `order` doesn't say which number is the day and it matters.
pub fn timestamp(date: &str, time: &str, order: &Order) -> Option<String> {
    let (year, month, day, inline) = match date_parts(date)? {
        DateParts::Ymd {
            year,
            month,
            day,
            time,
        } => (year, month, day, time),
        DateParts::Either {
            a,
            b,
            year,
            sep,
            time,
        } => {
            let said = match order.get(&sep) {
                Some(Reads::As(said)) => Some(*said),
                Some(Reads::Unclear) | None => None,
            };
            if said.is_none() && a != b && a <= 12 && b <= 12 {
                return None;
            }
            // a number over 12 is the day, whatever was said
            let day_first = a > 12 || (b <= 12 && said == Some(DayMonth::DayFirst));
            let (day, month) = if day_first { (a, b) } else { (b, a) };
            (year, month, day, time)
        }
    };
    let date = format!("{year:04}-{month:02}-{day:02}");
    Date::parse(&date)?;
    let time = strip(time);
    let time = if time.is_empty() {
        strip(&inline)
    } else {
        time
    };
    if time.is_empty() {
        return Some(format!("{date}T12:00:00"));
    }
    let Time {
        hour,
        minute,
        second,
        offset,
    } = time_of_day(time)?;
    Some(format!("{date}T{hour:02}:{minute:02}:{second:02}{offset}"))
}

// Which number is the day

/// Each separator's order as the values show it, and those where they don't
pub fn date_order<'a>(values: impl Iterator<Item = &'a str>) -> (Order, Vec<char>) {
    // by separator: whether a date shows day first, and whether one shows month first
    let mut seen: BTreeMap<char, (bool, bool)> = BTreeMap::new();
    let mut unclear = BTreeSet::new();
    for value in values {
        let Some(DateParts::Either { a, b, sep, .. }) = date_parts(value) else {
            continue;
        };
        if a > 12 && b <= 12 {
            seen.entry(sep).or_default().0 = true;
        } else if b > 12 && a <= 12 {
            seen.entry(sep).or_default().1 = true;
        } else if a != b {
            unclear.insert(sep);
        }
    }
    let guessed: Vec<char> = unclear
        .into_iter()
        .filter(|sep| !seen.contains_key(sep))
        .collect();
    let mut order: Order = seen
        .into_iter()
        .map(|(sep, shown)| {
            let reads = match shown {
                (true, true) => Reads::Unclear,
                (true, false) => Reads::As(DayMonth::DayFirst),
                _ => Reads::As(DayMonth::MonthFirst),
            };
            (sep, reads)
        })
        .collect();
    for &sep in &guessed {
        // slashes are read as American, dots and dashes as European
        let usual = if sep == '/' {
            DayMonth::MonthFirst
        } else {
            DayMonth::DayFirst
        };
        order.insert(sep, Reads::As(usual));
    }
    (order, guessed)
}

/// A date with this separator that shows what the two readings are: neither number over 12, they differ, and neither is 0
fn example(value: &str, sep: char) -> Option<Numeric<'_>> {
    // the forms tried before this one start with four digits, so it can be read alone
    numeric(strip(value)).filter(|d| {
        d.sep == sep && d.a != d.b && (1..=12).contains(&d.a) && (1..=12).contains(&d.b)
    })
}

/// One file's dates, each row the texts of its date cells. What was chosen by hand for a separator wins; without it
/// dotted dates stay as the file has them, day first, and `prefer`, how the person writes dates, reads the others.
pub fn read_dates<'a>(
    rows: &[impl AsRef<[&'a str]>],
    chosen: Option<&Answers>,
    prefer: Option<DayMonth>,
) -> DatesRead {
    let (mut order, guessed) = date_order(rows.iter().flat_map(|row| row.as_ref().iter().copied()));
    let mut unanswered = Vec::new();
    let mut questions = Vec::new();
    // at most three separators, so the rows are gone over no more than three times
    for sep in guessed {
        let answer = chosen.and_then(|answers| answers.get(&sep).copied());
        match answer {
            Some(answer) => {
                order.insert(sep, Reads::As(answer));
            }
            None => {
                unanswered.push(sep);
                if let Some(prefer) = prefer.filter(|_| sep != '.') {
                    order.insert(sep, Reads::As(prefer));
                }
            }
        }
        let mut first = None;
        let mut n: usize = 0;
        for row in rows {
            let mut such = row.as_ref().iter().filter_map(|value| example(value, sep));
            if let Some(found) = such.next() {
                n = n.saturating_add(1);
                first.get_or_insert(found);
            }
        }
        if let (Some(first), Some(&Reads::As(read_as))) = (first, order.get(&sep)) {
            questions.push(Question {
                sep,
                sample: first.written.to_owned(),
                items: readings(first.a, first.b, first.year),
                n,
                read_as,
                chosen: answer.is_some(),
            });
        }
    }
    DatesRead {
        order,
        guessed: unanswered,
        questions,
    }
}

/// Both readings of a date like a/b/year in words, month first then day first
fn readings(a: u32, b: u32, year: u32) -> Vec<String> {
    let month = |n: u32| {
        let at = usize::try_from(n).ok().and_then(|n| n.checked_sub(1));
        at.and_then(|at| MONTHS.get(at))
            .copied()
            .unwrap_or_default()
    };
    vec![
        format!("{b} {} {year}, month first", month(a)),
        format!("{a} {} {year}, day first", month(b)),
    ]
}

/// Whether a value's day and month could swap, among values that left its separator guessed
pub fn guessed_date(s: &str, guessed: &[char]) -> bool {
    matches!(
        date_parts(s),
        Some(DateParts::Either { a, b, sep, .. })
            if guessed.contains(&sep) && a != b && a.max(b) <= 12
    )
}

/// The review's note where nothing settles how a file's dates read
pub fn either_way(rel: &Rel, sep: char, as_read: DayMonth) -> String {
    let how = match as_read {
        DayMonth::DayFirst => "day/month",
        DayMonth::MonthFirst => "month/day",
    };
    format!(
        "{rel}: dates like 03{sep}04{sep}2025 could be read either way and nothing in the file settles it, so they \
         were read as {how}. Check the dates if that's wrong."
    )
}
