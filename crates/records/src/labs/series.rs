//! Lab charts ready to draw: each series in the person's units, judged, named and placed in its range, as
//! server/series.py makes them of the records page's data, by the page's own rules.

use std::collections::btree_map::Entry;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fmt;
use std::rc::Rc;
use std::sync::Arc;

use indexmap::IndexMap;
use pycompat::date::{Date, DateTime, Offset};
use pycompat::decimal::Dec;
use pycompat::json::{self, Int, Style, Value, py_str, truthy};
use pycompat::number::parse_float;
use pycompat::text::{decimal, first, is_space, join_words, lower, strip};
use pycompat::zone::Zone;
use sha2::{Digest, Sha256};

use crate::assemble::Assembled;
use crate::calc::{ranges, units};
use crate::error::{Limit, LogicError};
use crate::import::clinical::value_number_of;
use crate::keys::names::unit_key;
use crate::labs::map::carried;
use crate::labs::number::{DecimalComma, bound_at, spaces};
use crate::labs::ranges::flagged_critical;
use crate::labs::shown;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::{Event, Map, Point, Records, Series};
use crate::snapshot::rows::Rows;

/// The most bytes of text copied into one person's charts for each result or series that shows it: an import's name, a
/// unit's words, a nickname or a panel's name
pub const COPIED_MOST: usize = 64 << 20;

/// A result with a number
#[derive(Clone, PartialEq)]
pub struct ReadyPoint {
    /// The instant, in milliseconds from 1970
    pub t: i64,
    /// The person's day of it
    pub day: String,
    /// In the series' unit
    pub value: Option<f64>,
    /// The value as shown, its bound with it, without its unit
    pub said: String,
    pub low: Option<f64>,
    pub high: Option<f64>,
    pub range_said: Option<String>,
    /// "low", "high" or "flagged" (its report flags it and says neither way)
    pub flag: Option<&'static str>,
    /// 0 to 1 on a strip whose middle half is the range; none without a low and a high
    pub place: Option<f64>,
    /// The imports that brought it, the words shared by all that the same imports brought
    pub source: Arc<str>,
    /// It came since the person last left Latest
    pub new: bool,
    /// The places it is printed to
    pub decimals: u8,
    /// What its report gave, where that is shown in another unit
    pub reported: Option<String>,
    pub hidden: bool,
    /// The day its draw was put on by hand, where that is another than its own
    pub moved: Option<String>,
    pub critical: bool,
    /// The results it stands for: (place in the records' "labs", place in its "pts")
    pub copies: Vec<(usize, usize)>,
}

/// A result given in words
#[derive(Clone, PartialEq)]
pub struct ReadyText {
    pub t: i64,
    pub day: String,
    pub said: String,
    pub flag: Option<&'static str>,
    /// What its report expects, as printed
    pub range_said: Option<String>,
    /// It can't be told whether its report flags it
    pub unknown: bool,
    /// Its report expects other words
    pub other: bool,
    pub source: Arc<str>,
    pub new: bool,
    pub hidden: bool,
    pub moved: Option<String>,
}

/// One chart
#[derive(Clone, PartialEq)]
pub struct Ready {
    /// One of `keys`: what [`find`] finds it by
    pub key: String,
    pub name: String,
    pub panel: String,
    pub unit: String,
    /// Oldest first
    pub points: Vec<ReadyPoint>,
    pub texts: Vec<ReadyText>,
    /// The key of every lab whose results are on it, sorted
    pub keys: Vec<String>,
    /// Its name in the records
    pub recorded: String,
    /// Its first lab's code as its source gave it, "" with none
    pub code: String,
    /// The records' "labs" on it, by their places there
    pub labs: Vec<usize>,
    /// The test it is of
    pub test: String,
}

/// The type's name only: these hold what records say
macro_rules! named_only {
    ($($name:ident)*) => {$(
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

named_only!(ReadyPoint ReadyText Ready);

/// A number as JavaScript writes it
pub fn js_number(x: f64) -> String {
    if x.is_nan() {
        return "NaN".to_owned();
    }
    if x.is_infinite() {
        let said = if x > 0.0 { "Infinity" } else { "-Infinity" };
        return said.to_owned();
    }
    if x == 0.0 {
        return "0".to_owned();
    }
    let written = pycompat::float_repr(x);
    if (1e-6..1e21).contains(&x.abs()) {
        let mut plain = Dec::parse(&written).map_or(written, |d| d.plain());
        if plain.ends_with(".0") {
            plain.truncate(plain.len() - 2);
        }
        return plain;
    }
    match written.split_once('e') {
        Some((digits, power)) => {
            let (sign, power) = power.split_at_checked(1).unwrap_or(("+", power));
            format!("{digits}e{sign}{}", power.trim_start_matches('0'))
        }
        None => written,
    }
}

/// Whether `x` is halfway between two numbers of this many places
fn halfway(x: f64, places: u8) -> bool {
    let bits = x.to_bits();
    let power = i64::try_from((bits >> 52) & 0x7ff).unwrap_or_default();
    let mut mantissa = bits & ((1 << 52) - 1);
    if power != 0 {
        mantissa |= 1 << 52;
    }
    // x is an odd number times two to the power: halfway has one binary place more than the decimal places
    let power = power.max(1) - 1075 + i64::from(mantissa.trailing_zeros());
    mantissa != 0 && power == -1 - i64::from(places)
}

/// `toFixed`: a tie goes away from zero
pub fn fixed(x: f64, places: u8) -> String {
    if !x.is_finite() || x.abs() >= 1e21 {
        return js_number(x);
    }
    let x = if x == 0.0 { 0.0 } else { x };
    let shown = usize::from(places);
    if !halfway(x, places) {
        return format!("{x:.shown$}");
    }
    // one place more writes it out exactly, its last digit a 5: dropped, and the one before counted up
    let mut digits: Vec<char> = format!("{:.*}", shown + 1, x.abs()).chars().collect();
    digits.pop();
    if places == 0 {
        digits.pop();
    }
    let mut carry = true;
    for c in digits.iter_mut().rev() {
        match c.to_digit(10) {
            Some(9) => *c = '0',
            Some(d) => {
                *c = char::from_digit(d + 1, 10).unwrap_or(*c);
                carry = false;
                break;
            }
            None => {}
        }
    }
    let sign = if x < 0.0 { "-" } else { "" };
    let one = if carry { "1" } else { "" };
    format!("{sign}{one}{}", digits.into_iter().collect::<String>())
}

/// `fmtNum`: whole from 100, one place from 10, else two
pub fn short(x: f64) -> String {
    let size = x.abs();
    if size >= 100.0 {
        return fixed(x, 0);
    }
    let shown = fixed(x, if size >= 10.0 { 1 } else { 2 });
    js_number(parse_float(&shown).unwrap_or(x))
}

/// `ucFmt`: a converted number to as many figures as it was reported with, at least 3
pub fn figures(x: f64, figures: usize) -> String {
    if !x.is_finite() {
        return String::new();
    }
    if x == 0.0 {
        return "0".to_owned();
    }
    let figures = u32::try_from(figures.clamp(3, 1000)).unwrap_or(1000);
    let places = f64::from(figures) - 1.0 - libm::floor(libm::log10(x.abs()));
    // 0 to 100, and whole
    let places = places.clamp(0.0, 100.0);
    let places = (0..100_u8).find(|&p| f64::from(p) >= places).unwrap_or(100);
    fixed(x, places)
}

/// A printed value's bound (its spaces before it), and what follows it
fn bound_of(text: &str) -> (Option<&str>, &str) {
    let from = spaces(text, 0);
    match bound_at(text, from) {
        Some(end) => (text.get(from..end), text.get(end..).unwrap_or_default()),
        None => (None, text),
    }
}

/// `valueRead`: a printed value's bound as printed, its number and its figures; none for what isn't a number
pub fn value_read(text: &str) -> Option<(String, f64, usize)> {
    let x = value_number_of(text, DecimalComma::Unknown)?.value;
    let (bound, rest) = bound_of(text);
    let digits = rest.split(['e', 'E']).next().unwrap_or_default();
    let digits = digits.chars().filter(char::is_ascii_digit);
    let figures = digits.skip_while(|&c| c == '0').count();
    let bound = bound.map_or_else(String::new, |bound| {
        let gap = rest.len() - rest.trim_start_matches(is_space).len();
        format!("{bound}{}", rest.get(..gap).unwrap_or_default())
    });
    Some((bound, x, figures.max(1)))
}

/// `numberRead`'s places: those a value is printed to
pub fn decimals_of(text: &str) -> Option<u8> {
    value_number_of(text, DecimalComma::Unknown)?;
    let rest = lower(bound_of(text).1);
    let (whole, power) = rest.split_once('e').unwrap_or((&rest, ""));
    // more than one mark: the last is the decimal one
    let places = whole.rsplit_once(['.', ',']).map_or(0, |(_, after)| {
        after.chars().filter(char::is_ascii_digit).count()
    });
    let places = u32::try_from(places).map_or(100.0, f64::from);
    let places = (places - parse_float(power).unwrap_or(0.0)).clamp(0.0, 100.0);
    Some(
        (0..100_u8)
            .find(|&p| f64::from(p) + 1.0 > places)
            .unwrap_or(100),
    )
}

/// `numberShaped`: whether it is printed as a number, though it may not be read
pub fn shaped(text: &str) -> bool {
    let rest: String = strip(bound_of(text).1)
        .chars()
        .filter(|&c| !matches!(c, '\u{a0}' | '\u{202f}' | '\''))
        .collect();
    let number = rest.strip_prefix(['-', '+']).unwrap_or(&rest);
    let (mantissa, power) = match number.split_once(['e', 'E']) {
        Some((mantissa, power)) => {
            let digits = power.strip_prefix(['-', '+']).unwrap_or(power);
            (mantissa, Some(digits))
        }
        None => (number, None),
    };
    mantissa.ends_with(|c: char| c.is_ascii_digit())
        && mantissa
            .chars()
            .all(|c| c.is_ascii_digit() || c == '.' || c == ',')
        && power.is_none_or(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_digit()))
}

const DAY_MS: i64 = 86_400_000;
/// 1970-01-01's `toordinal()`
const EPOCH: i64 = 719_163;
const QUARTER_MS: i64 = 900_000;

/// `dates.js`'s reading of times in one zone, one offset a quarter hour kept, as offsets change on one
struct Clock<'a> {
    zone: &'a Zone,
    offsets: HashMap<i64, i64>,
}

impl<'a> Clock<'a> {
    fn new(zone: &'a Zone) -> Clock<'a> {
        Clock {
            zone,
            offsets: HashMap::new(),
        }
    }

    /// What to add to an instant for the wall clock
    fn offset(&mut self, ms: i64) -> i64 {
        let quarter = ms.div_euclid(QUARTER_MS);
        let zone = self.zone;
        *self.offsets.entry(quarter).or_insert_with(|| {
            let at = at(quarter.saturating_mul(QUARTER_MS / 1000));
            let local = at.and_then(|at| zone.local(&at));
            // none on the first or last day there is
            local
                .and_then(|local| local.offset)
                .map_or(0, |Offset(seconds, micros)| {
                    i64::from(seconds) * 1000 + i64::from(micros / 1000)
                })
        })
    }

    /// `zFromWall`: the instant the clock says `ms`, as if that were UTC
    fn of_wall(&mut self, ms: i64) -> i64 {
        let first = self.offset(ms);
        ms - self.offset(ms - first)
    }

    /// `isoDay`
    fn day(&mut self, ms: i64) -> String {
        let last = Date {
            year: 9999,
            month: 12,
            day: 31,
        };
        let n = (ms + self.offset(ms)).div_euclid(DAY_MS) + EPOCH;
        let date = Date::from_ordinal(n.clamp(1, last.ordinal()));
        date.map_or_else(String::new, |date| date.isoformat())
    }
}

/// The instant so many seconds after 1970, in UTC
fn at(seconds: i64) -> Option<DateTime> {
    let date = Date::from_ordinal(seconds.div_euclid(86_400) + EPOCH)?;
    let within = seconds.rem_euclid(86_400);
    Some(DateTime {
        date,
        hour: u8::try_from(within / 3600).ok()?,
        minute: u8::try_from(within / 60 % 60).ok()?,
        second: u8::try_from(within % 60).ok()?,
        micro: 0,
        offset: Some(Offset(0, 0)),
    })
}

/// A wall clock's time as ms, as if UTC, or none where there is no such time. A 30 February is 2 March, as to a browser.
fn wall(year: i64, month: i64, day: i64, hour: i64, minute: i64, second: i64) -> Option<i64> {
    let real = year > 0 && (1..=12).contains(&month) && (1..=31).contains(&day);
    if !real || minute > 59 || second > 59 || (hour, minute, second) > (24, 0, 0) {
        return None;
    }
    let first = Date {
        year: u16::try_from(year).ok()?,
        month: u8::try_from(month).ok()?,
        day: 1,
    };
    let days = first.ordinal() + day - 1 - EPOCH;
    Some(days * DAY_MS + (hour * 3600 + minute * 60 + second) * 1000)
}

/// A place in a time's text
#[derive(Clone, Copy)]
struct Reading<'a>(&'a str);

impl<'a> Reading<'a> {
    /// One of these characters, passed
    fn one(&mut self, of: &[char]) -> Option<char> {
        let c = self.0.chars().next().filter(|c| of.contains(c))?;
        self.0 = self.0.get(c.len_utf8()..).unwrap_or_default();
        Some(c)
    }

    /// The characters that fit, as many as there are
    fn run(&mut self, fits: impl Fn(char) -> bool) -> &'a str {
        let end = self.0.find(|c| !fits(c)).unwrap_or(self.0.len());
        let (run, rest) = self.0.split_at_checked(end).unwrap_or((self.0, ""));
        self.0 = rest;
        run
    }

    /// A number of so many digits: exactly, no fewer, whatever follows
    fn digits(&mut self, count: usize) -> Option<i64> {
        let (digits, rest) = self.0.split_at_checked(count)?;
        if !digits.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        self.0 = rest;
        digits.parse().ok()
    }

    /// All the digits there are, where there are `low` to `high` of them
    fn number(&mut self, low: usize, high: usize) -> Option<(i64, usize)> {
        let run = self.run(|c| c.is_ascii_digit());
        let fits = (low..=high).contains(&run.len());
        fits.then(|| run.parse().ok())
            .flatten()
            .map(|n| (n, run.len()))
    }

    /// Spaces (`\s` of ASCII), whether there were any
    fn gap(&mut self) -> bool {
        !self.run(|c| matches!(c, ' ' | '\t'..='\r')).is_empty()
    }
}

/// `Z` or `±hh:?mm` to the end of a time, or nothing: minutes east where an offset is written
fn zone_part(rest: &str) -> Option<(bool, Option<(i64, i64)>)> {
    match rest {
        "" => Some((false, None)),
        "Z" | "z" => Some((true, None)),
        _ => {
            let mut at = Reading(rest);
            let sign = if at.one(&['+', '-'])? == '+' { 1 } else { -1 };
            let hours = at.digits(2)?;
            at.one(&[':']);
            let minutes = at.digits(2)?;
            at.0.is_empty()
                .then_some((false, Some((hours * sign, minutes * sign))))
        }
    }
}

/// An ISO time's parts, as far as they go
#[derive(Clone, Copy, Default)]
struct Iso<'a> {
    year: i64,
    month: Option<i64>,
    day: Option<i64>,
    clock: Option<(i64, i64)>,
    second: Option<i64>,
    fraction: &'a str,
}

/// A time's parts, whether it says Z, and the hours and minutes of an offset written
type Zoned<'a> = (Iso<'a>, bool, Option<(i64, i64)>);

/// `_TIME`: the parts of an ISO time with its zone. Of the ways to read it, the longest date and time that leaves a
/// zone or nothing is taken.
fn iso(text: &str) -> Option<Zoned<'_>> {
    let mut at = Reading(text);
    let mut parts = Iso {
        year: at.digits(4)?,
        ..Iso::default()
    };
    let mut ways = vec![(parts, at.0)];
    let mut read_on = || {
        at.one(&['-'])?;
        parts.month = Some(at.digits(2)?);
        ways.push((parts, at.0));
        at.one(&['-'])?;
        parts.day = Some(at.digits(2)?);
        ways.push((parts, at.0));
        at.one(&['T', 't', ' '])?;
        let hour = at.digits(2)?;
        at.one(&[':'])?;
        parts.clock = Some((hour, at.digits(2)?));
        ways.push((parts, at.0));
        at.one(&[':'])?;
        parts.second = Some(at.digits(2)?);
        ways.push((parts, at.0));
        at.one(&['.'])?;
        parts.fraction = at.run(|c| c.is_ascii_digit());
        (!parts.fraction.is_empty()).then(|| ways.push((parts, at.0)))
    };
    let _ = read_on(); // weakened: where the text ends early, the ways found so far are kept
    ways.into_iter()
        .rev()
        .find_map(|(parts, rest)| zone_part(rest).map(|(utc, offset)| (parts, utc, offset)))
}

const MONTHS: [&str; 12] = [
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
];

/// A month's name: three letters or more, by the first three; 0 for no month's
fn month(at: &mut Reading<'_>) -> Option<i64> {
    let name = at.run(|c| c.is_ascii_alphabetic());
    let first = name.get(..3)?.to_ascii_lowercase();
    let found = MONTHS.iter().zip(1..).find(|(m, _)| **m == first);
    Some(found.map_or(0, |(_, n)| n))
}

/// A year of four figures, or of two where `short` lets it be
fn year(at: &mut Reading<'_>, short: bool) -> Option<i64> {
    match at.number(2, 4)? {
        (y, 4) => Some(y),
        (y, 2) if short => Some(y + if y < 50 { 2000 } else { 1900 }),
        _ => None,
    }
}

/// The date of a time typed by hand: its year, month (0 for a name that is none) and day
fn typed_date(at: &mut Reading<'_>) -> Option<(i64, i64, i64)> {
    if at.0.starts_with(|c: char| c.is_ascii_alphabetic()) {
        // "Jan 5, 2026"
        let m = month(at)?;
        at.gap().then_some(())?;
        let (d, _) = at.number(1, 2)?;
        at.one(&[',']);
        at.gap().then_some(())?;
        return Some((year(at, false)?, m, d));
    }
    let (first, count) = at.number(1, 4)?;
    if count == 4 {
        // "2026-1-5"
        at.one(&['-', '/', '.'])?;
        let (m, _) = at.number(1, 2)?;
        at.one(&['-', '/', '.'])?;
        let (d, _) = at.number(1, 2)?;
        return Some((first, m, d));
    }
    if count == 3 {
        return None;
    }
    if at.one(&['/']).is_some() {
        // "1/5/2026", the month first
        let (d, _) = at.number(1, 2)?;
        at.one(&['/'])?;
        return Some((year(at, true)?, first, d));
    }
    // "5 January 2026"
    at.gap().then_some(())?;
    let m = month(at)?;
    at.gap().then_some(())?;
    Some((year(at, false)?, m, first))
}

/// A time of day typed after a date, and whether it says AM or PM; none where it can't be read
fn typed_clock(at: &mut Reading<'_>) -> Option<(i64, i64, i64, bool)> {
    let comma = at.one(&[',']).is_some();
    let gap = at.gap();
    if at.0.is_empty() {
        return (!comma).then_some((0, 0, 0, false));
    }
    gap.then_some(())?;
    let (mut hour, _) = at.number(1, 2)?;
    at.one(&[':'])?;
    let minute = at.digits(2)?;
    let second = match at.one(&[':']) {
        Some(_) => at.digits(2)?,
        None => 0,
    };
    at.gap();
    let half = at.one(&['a', 'A', 'p', 'P']);
    if let Some(half) = half {
        at.one(&['m', 'M'])?;
        if !(1..=12).contains(&hour) {
            return None;
        }
        hour = hour % 12 + if matches!(half, 'p' | 'P') { 12 } else { 0 };
    }
    at.gap();
    at.0.is_empty()
        .then_some((hour, minute, second, half.is_some()))
}

/// `zParse`: a time's instant in ms, or none for one the page can't read
fn read_time<'a>(text: &str, own: &mut Clock<'a>, machine: &mut Clock<'a>) -> Option<i64> {
    let Some((parts, utc, offset)) = iso(text) else {
        let mut at = Reading(text);
        at.gap();
        let (y, m, d) = typed_date(&mut at)?;
        let (hour, minute, second, half) = typed_clock(&mut at)?;
        let ms = wall(y, m, d, hour, minute, second)?;
        // one with AM or PM the browser reads by its own machine's zone, whatever theirs is
        let clock = if half { machine } else { own };
        return Some(clock.of_wall(ms));
    };
    if let Some((hours, minutes)) = offset
        && (parts.clock.is_none() || hours.abs() > 23 || minutes.abs() > 59)
    {
        return None;
    }
    // a day alone is its noon
    let noon = parts.day.is_some_and(|d| d != 0) && parts.clock.is_none() && !utc;
    let (hour, minute) = match parts.clock {
        _ if noon => (12, 0),
        Some(clock) => clock,
        None => (0, 0),
    };
    let one = |n: Option<i64>| n.filter(|&n| n != 0).unwrap_or(1);
    let (month, day) = (one(parts.month), one(parts.day));
    let second = parts.second.unwrap_or(0);
    let mut ms = wall(parts.year, month, day, hour, minute, second)?;
    let thousandths = parts.fraction.chars().chain("000".chars()).take(3);
    ms += thousandths.fold(0, |n, c| n * 10 + c.to_digit(10).map_or(0, i64::from));
    Some(match offset {
        _ if utc => ms,
        Some((hours, minutes)) => ms - (hours * 60 + minutes) * 60_000,
        None => own.of_wall(ms),
    })
}

/// A time's instant in milliseconds, as the page reads it: one with no offset is read by `zone`'s clock, and a date
/// typed with AM or PM by `machine`'s. None for one the page can't read.
pub fn instant(text: &str, zone: &Zone, machine: &Zone) -> Option<i64> {
    read_time(text, &mut Clock::new(zone), &mut Clock::new(machine))
}

/// `_Zone.from_wall`: the instant the clock of `zone` says `ms`, as if that were UTC
pub fn from_wall(ms: i64, zone: &Zone) -> i64 {
    Clock::new(zone).of_wall(ms)
}

/// What follows the day in a record's time as `zone`'s clock shows it: `T08:30`, or nothing for a day alone. None for
/// one that isn't written as a time of the records (`phone_timeline._Times.at`)
pub fn clock_of(text: &str, zone: &Zone) -> Option<String> {
    iso(text)?;
    let mut clock = Clock::new(zone);
    let ms = read_time(text, &mut clock, &mut Clock::new(zone))?;
    if !text.contains(':') {
        return Some(String::new());
    }
    let seconds = (ms + clock.offset(ms)).div_euclid(1000).rem_euclid(86_400);
    Some(format!("T{:02}:{:02}", seconds / 3600, seconds / 60 % 60))
}

/// `isoDay`: the day `zone`'s clock shows at an instant
pub fn day(ms: i64, zone: &Zone) -> String {
    Clock::new(zone).day(ms)
}

/// The two clocks one person's times are read by
struct Clocks<'a> {
    own: Clock<'a>,
    machine: Clock<'a>,
}

impl Clocks<'_> {
    fn instant(&mut self, value: Option<&Value>) -> Option<i64> {
        match value {
            Some(Value::Str(text)) => read_time(text, &mut self.own, &mut self.machine),
            _ => None,
        }
    }

    fn day(&mut self, ms: i64) -> String {
        self.own.day(ms)
    }
}

/// The imports with lab results new to `user` on the rows' profile since they last left Latest; empty with no marker
pub fn new_to(rows: &Rows, user: i64) -> Vec<i64> {
    let Some(seen) = rows.latest_seen.iter().find(|s| s.user_id == user) else {
        return Vec::new();
    };
    let with_results: HashSet<i64> = rows.results.iter().map(|r| r.import_id).collect();
    let mut new: Vec<i64> = rows
        .imports
        .iter()
        .filter(|i| i.profile_id == seen.profile_id && i.id > seen.import_id)
        .filter(|i| i.created_by != Some(user) && with_results.contains(&i.id))
        .map(|i| i.id)
        .collect();
    new.sort_unstable();
    new
}

/// What is left of [`COPIED_MOST`]
struct Room(usize);

impl Room {
    fn take(&mut self, bytes: usize) -> Result<(), LogicError> {
        let left = self.0.checked_sub(bytes);
        self.0 = left.ok_or(LogicError::TooMuch(Limit::Copies))?;
        Ok(())
    }
}

/// A value's text where it is one, as Python's `str(x or "")`
fn said_of(value: Option<&Value>) -> String {
    value.map_or_else(String::new, |v| {
        if truthy(v) { py_str(v) } else { String::new() }
    })
}

fn finite(value: Option<&Value>) -> Option<f64> {
    match value {
        Some(Value::Int(n)) => n.to_f64().filter(|x| x.is_finite()),
        Some(Value::Float(x) | Value::Decimal(x, _)) => Some(*x).filter(|x| x.is_finite()),
        _ => None,
    }
}

fn object(value: Option<&Value>) -> Option<&Map> {
    match value {
        Some(Value::Object(map)) => Some(map),
        _ => None,
    }
}

fn list(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn text_at<'a>(map: &'a Map, key: &str) -> Option<&'a str> {
    match map.get(key) {
        Some(Value::Str(text)) => Some(text),
        _ => None,
    }
}

/// An import's number as the records' parts are compared by it: 1 and 1.0 are one
fn import_of(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "n".to_owned(),
        Some(Value::Int(Int::Small(n))) => n.to_string(),
        Some(Value::Bool(b)) => u8::from(*b).to_string(),
        Some(Value::Float(x) | Value::Decimal(x, _)) if x.fract() == 0.0 => format!("{x:.0}"),
        Some(Value::Str(text)) => format!("s{text}"),
        Some(_) => "?".to_owned(),
    }
}

/// A result's number as a key to look it up by
fn bits(x: Option<f64>) -> Option<u64> {
    x.map(|x| if x == 0.0 { 0 } else { x.to_bits() })
}

/// Of the lab events at one instant: whether their lab day is another than theirs, their place in the walk, and that
/// day
type Best = (bool, (usize, usize), Rc<str>);

#[derive(Default)]
struct OfDay<'a> {
    all: BTreeMap<i64, Best>,
    named: HashMap<&'a str, BTreeMap<i64, Best>>,
}

fn keep(at: &mut BTreeMap<i64, Best>, t: i64, best: &Best) {
    match at.entry(t) {
        Entry::Vacant(empty) => {
            empty.insert(best.clone());
        }
        Entry::Occupied(mut held) => {
            if (best.0, best.1) < (held.get().0, held.get().1) {
                held.insert(best.clone());
            }
        }
    }
}

/// The lab days that list one event
struct Listed {
    /// The first of them, by its place in the walk
    first: (usize, Rc<str>),
    days: HashSet<Rc<str>>,
    /// The days of those that were put there or merged by hand, at most two
    edited: Vec<Rc<str>>,
}

/// The day the draw of a result was put on by hand, by its import, its series' name and its instant
struct PutElsewhere<'a> {
    of: HashMap<(String, String), OfDay<'a>>,
}

impl<'a> PutElsewhere<'a> {
    /// `_put_elsewhere`: which results are a draw's is told as a lab day's badge tells it, by the lab events it lists.
    /// Each listed event is looked at once, however many lab days list it.
    fn new(records: &'a Records, clocks: &mut Clocks<'_>) -> PutElsewhere<'a> {
        let mut out = PutElsewhere { of: HashMap::new() };
        let mut edited = BTreeSet::new();
        for edit in list(records.rest.get("edits")) {
            let Some(edit) = object(Some(edit)) else {
                continue;
            };
            let moves =
                matches!(edit.get("action"), Some(Value::Str(a)) if a == "date" || a == "merge");
            if moves && edit.get("found").is_some_and(truthy) {
                edited.extend(list(edit.get("ids")).iter().filter_map(small));
            }
        }
        if edited.is_empty() {
            return out;
        }
        let events: IndexMap<i64, &Event> = records.events.iter().map(|e| (e.id, e)).collect();
        let mut listed: IndexMap<i64, Listed> = IndexMap::new();
        let mut walked = 0;
        for event in events.values().filter(|e| &*e.kind == "lab") {
            let Some(details) = object(records.details.get(&event.id.to_string())) else {
                continue;
            };
            let on = clocks.instant(event.get("t").as_deref());
            let (Some(on), Some(Value::Array(ids))) = (on, details.get("ids")) else {
                continue;
            };
            let on: Rc<str> = clocks.day(on).into();
            for id in ids.iter().filter_map(small) {
                if !events.contains_key(&id) {
                    continue;
                }
                walked += 1;
                let entry = listed.entry(id).or_insert_with(|| Listed {
                    first: (walked, on.clone()),
                    days: HashSet::new(),
                    edited: Vec::new(),
                });
                entry.days.insert(on.clone());
                if edited.contains(&event.id)
                    && entry.edited.len() < 2
                    && !entry.edited.contains(&on)
                {
                    entry.edited.push(on.clone());
                }
            }
        }
        let mut put = false;
        for (id, days) in &listed {
            let Some(event) = events.get(id) else {
                continue;
            };
            let import = import_of(event.get("imp").as_deref());
            let own = (
                event.get("t").and_then(|t| clocks.instant(Some(&t))),
                &[][..],
            );
            let folded =
                list(event.rest.get("folded"))
                    .iter()
                    .filter_map(|f| match list(Some(f)) {
                        [import, t, Value::Array(names)] => {
                            Some((import, clocks.instant(Some(t)), names.as_slice()))
                        }
                        _ => None,
                    });
            let folded: Vec<_> = folded
                .map(|(import, t, names)| (import_of(Some(import)), t, names))
                .collect();
            let all = std::iter::once((import, own.0, own.1)).chain(folded);
            for (place, (import, t, names)) in all.enumerate() {
                let Some(t) = t else { continue };
                let day = clocks.day(t);
                put |= days.edited.len() > 1 || days.edited.first().is_some_and(|on| **on != *day);
                // of those listed on the day itself any will do: each says that day
                let best: Best = if days.days.contains(day.as_str()) {
                    (false, (0, place), day.as_str().into())
                } else {
                    (true, (days.first.0, place), days.first.1.clone())
                };
                let held = out.of.entry((import, day)).or_default();
                keep(&mut held.all, t, &best);
                for name in names {
                    if let Value::Str(name) = name {
                        keep(held.named.entry(name).or_default(), t, &best);
                    }
                }
            }
        }
        if !put {
            out.of.clear();
        }
        out
    }

    /// The day, where that is another than the result's own
    fn moved(&self, import: &str, name: &str, t: i64, clocks: &mut Clocks<'_>) -> Option<String> {
        if self.of.is_empty() {
            return None;
        }
        let day = clocks.day(t);
        let held = self.of.get(&(import.to_owned(), day.clone()))?;
        let at = held.named.get(name).unwrap_or(&held.all);
        let near =
            |(&when, best): (&i64, &Best)| (when.abs_diff(t), best.0, best.1, best.2.clone());
        let before = at.range(..=t).next_back().map(near);
        let after = at.range(t..).next().map(near);
        let (_, _, _, on) = before.into_iter().chain(after).min()?;
        (*on != *day).then(|| on.to_string())
    }
}

fn small(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Bool(b) => Some(i64::from(*b)),
        _ => None,
    }
}

/// A result with a number, as the page's steps work on it
struct Drawn<'a> {
    at: &'a str,
    t: i64,
    v: Option<f64>,
    lo: Option<f64>,
    hi: Option<f64>,
    flag: ranges::Flag,
    text: String,
    source: ranges::Source,
    critical: bool,
    edge: String,
    was: Option<String>,
    orig: Option<String>,
    import: Rc<str>,
    also: Vec<Rc<str>>,
    of: Vec<(usize, usize)>,
    same: &'a [Value],
    apart: Option<&'a Value>,
    hidden: bool,
    moved: Option<String>,
}

/// A result in words, as the page's steps work on it
struct Worded<'a> {
    at: &'a str,
    t: i64,
    said: String,
    flag: String,
    range: String,
    unknown: bool,
    other: bool,
    import: Rc<str>,
    hidden: bool,
    moved: Option<String>,
}

/// A series as the page's steps work on it
struct Charted<'a> {
    labs: Vec<usize>,
    test: &'a str,
    of: String,
    code: String,
    unit: Option<String>,
    uk: Option<&'a str>,
    panel: Option<&'a str>,
    own: Vec<String>,
    more: Vec<String>,
    conv: &'a Value,
    join: Option<(&'a Value, &'a Value)>,
    alias: Option<&'a Value>,
    converted: bool,
    points: Vec<Drawn<'a>>,
    texts: Vec<Worded<'a>>,
}

const NULL: Value = Value::Null;

/// The key of a lab as an import holds it: its test, code and unit's form, then its importer
fn key_of(ident: &[Value]) -> Option<String> {
    let [test, code, unit, importer] = ident else {
        return None;
    };
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    let said = |of: Vec<Value>| {
        let hash = Sha256::digest(json::write(&Value::Array(of), style).as_bytes());
        hash.iter().map(|b| format!("{b:02x}")).collect::<String>()
    };
    let unit = Value::Str(unit_key(&said_of(Some(unit))));
    let lab = said(vec![test.clone(), code.clone(), unit]);
    let importer = said(vec![importer.clone()]);
    Some(format!("{}{}", lab.get(..TEST)?, importer.get(..8)?))
}

/// The figures of a key that say its test, code and unit; the rest say its importer
const TEST: usize = 20;

/// `loinc:([\w-]+)` at the start, of ASCII
fn loinc_in(key: &str) -> &str {
    let code = key.strip_prefix("loinc:").unwrap_or_default();
    let end = code
        .find(|c: char| !(c.is_ascii_alphanumeric() || c == '_' || c == '-'))
        .unwrap_or(code.len());
    code.get(..end).unwrap_or_default()
}

/// `summary.OWN_UNIT`: a value and a unit of its own, "37 Cel"
pub(crate) fn own_unit(text: &str) -> Option<(&str, &str)> {
    let (value, rest) = strip(text).split_once(is_space)?;
    let unit = rest.trim_start_matches(is_space);
    let first = unit.chars().next()?;
    let one = !unit.contains(is_space) && decimal(first).is_none() && first != '-';
    one.then_some((value, unit))
}

/// `_range_words`: a limit that leaves its edge out as printed, "< 5"
fn range_words(p: &Drawn<'_>) -> Option<String> {
    let sign = |edge, left: &'static str, with: &'static str| {
        if p.edge.contains(edge) { left } else { with }
    };
    match (p.lo, p.hi) {
        (Some(lo), Some(hi)) => Some(format!("{}–{}", js_number(lo), js_number(hi))),
        (None, Some(hi)) => Some(format!("{} {}", sign('<', "<", "≤"), js_number(hi))),
        (Some(lo), None) => Some(format!("{} {}", sign('>', ">", "≥"), js_number(lo))),
        (None, None) => None,
    }
}

/// `ucSeries`: a series put in another unit, in place, the value in it being value x a + b
fn convert(
    s: &mut Charted<'_>,
    to: &str,
    a: f64,
    b: f64,
    room: &mut Room,
) -> Result<(), LogicError> {
    let alias = s.alias.filter(|alias| truthy(alias));
    // the person said it's that unit written another way
    let as_is = alias.is_some() && a == 1.0 && b == 0.0;
    let came = units::said(s.unit.as_deref().unwrap_or_default());
    let alias = alias.map_or_else(String::new, |alias| {
        format!("; you said it's the same unit as {}", py_str(alias))
    });
    (s.unit, s.uk, s.converted) = (Some(to.to_owned()), None, true);
    for p in &mut s.points {
        let shown = match (&*p.text, p.v) {
            ("", None) => String::new(),
            ("", Some(v)) => short(v),
            (text, _) => text.to_owned(),
        };
        let read = (!p.text.is_empty()).then(|| value_read(&shown)).flatten();
        // one with a unit of its own, or that is no number, is said without the series' unit after it
        let own = p.was.is_some()
            || !p.text.is_empty() && read.is_none() && !(p.v.is_some() && shaped(&shown));
        let mut orig = p.was.clone().unwrap_or_else(|| shown.clone());
        if !own {
            room.take(came.len())?;
            orig.push(' ');
            orig.push_str(&came);
        }
        if let Some(words) = range_words(p).filter(|_| p.source != ranges::Source::Settings) {
            orig.push_str(", ref ");
            orig.push_str(&words);
        }
        room.take(alias.len())?;
        orig.push_str(&alias);
        p.orig = Some(orig);
        p.v = p.v.map(|v| v * a + b);
        for limit in [&mut p.lo, &mut p.hi] {
            *limit = limit.and_then(|x| {
                let sig = value_read(&js_number(x)).map_or(3, |(_, _, sig)| sig);
                // past the largest number: no limit, rather than one of 0
                parse_float(&figures(x * a + b, sig))
            });
        }
        if p.text.is_empty() || as_is {
            continue;
        }
        if let Some(v) = p.v {
            let (bound, sig) = match read {
                Some((bound, _, sig)) => (bound, sig),
                None => (bound_of(&shown).0.unwrap_or_default().to_owned(), 3),
            };
            p.text = bound + &figures(v, sig);
        } else if let Some((bound, x, sig)) = read {
            p.text = bound + &figures(x * a + b, sig);
        }
    }
    Ok(())
}

/// `_standing`: a result that came twice is hidden, or its draw put on another day, only where that is so of every copy
fn standing<'a>(
    copies: impl Iterator<Item = (bool, &'a Option<String>)>,
) -> (bool, Option<String>) {
    let first = copies.min_by_key(|(hidden, moved)| (*hidden, moved.is_some()));
    first.map_or((false, None), |(hidden, moved)| (hidden, moved.clone()))
}

/// Places of results: (series, place in its list)
type Places = Vec<(usize, usize)>;

/// `_words`: a result in words that came twice is judged as one
fn words(series: &mut [Charted<'_>]) {
    let mut copies: IndexMap<(&str, &str, String), Places> = IndexMap::new();
    for (i, s) in series.iter().enumerate() {
        for (n, p) in s.texts.iter().enumerate() {
            let key = (s.test, p.at, join_words(&p.said));
            copies.entry(key).or_default().push((i, n));
        }
    }
    let groups: Vec<Places> = copies.into_values().collect();
    for group in groups {
        let held = || {
            group
                .iter()
                .filter_map(|&(i, n)| series.get(i)?.texts.get(n))
        };
        let (hidden, moved) = standing(held().map(|p| (p.hidden, &p.moved)));
        let flagged = held().any(|p| !p.flag.is_empty());
        let other = !flagged && held().any(|p| p.other);
        for &(i, n) in &group {
            if let Some(p) = series.get_mut(i).and_then(|s| s.texts.get_mut(n)) {
                (p.hidden, p.moved) = (hidden, moved.clone());
                if other || flagged {
                    (p.unknown, p.other) = (other, other);
                }
            }
        }
    }
}

/// `_joined`: the series of one test and unit put together, a result that came twice shown once. The first of each keeps
/// its panel.
fn joined(series: Vec<Charted<'_>>) -> Vec<Charted<'_>> {
    let forms: HashMap<Option<String>, &str> = series
        .iter()
        .filter_map(|s| Some((s.unit.clone(), s.uk?)))
        .collect();
    let mut by: IndexMap<(&str, Option<String>), Charted<'_>> = IndexMap::new();
    for s in series {
        let form = match s.uk {
            Some(uk) => Some(uk.to_owned()),
            None => forms
                .get(&s.unit)
                .map(|&uk| uk.to_owned())
                .or_else(|| s.unit.clone()),
        };
        match by.entry((s.test, form)) {
            indexmap::map::Entry::Vacant(empty) => {
                empty.insert(s);
            }
            indexmap::map::Entry::Occupied(mut held) => {
                let have = held.get_mut();
                have.points.extend(s.points);
                have.texts.extend(s.texts);
                have.own.extend(s.own);
                have.more.extend(s.more);
                have.labs.extend(s.labs);
            }
        }
    }
    let mut out: Vec<Charted<'_>> = by.into_values().collect();
    for s in &mut out {
        // of two at one time a flagged one last, one import's too
        s.points
            .sort_by_key(|p| (p.t, p.flag != ranges::Flag::None));
        s.texts.sort_by_key(|p| p.t);
        s.points = once(std::mem::take(&mut s.points));
    }
    out
}

/// Each result once, with the imports of its copies
fn once(points: Vec<Drawn<'_>>) -> Vec<Drawn<'_>> {
    let mut kept: Vec<Drawn<'_>> = Vec::with_capacity(points.len());
    let mut seen = HashMap::new();
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    for p in points {
        let key = (
            p.at,
            bits(p.v),
            strip(&p.text).to_owned(),
            bits(p.lo),
            bits(p.hi),
            p.flag.as_str(),
            p.edge.clone(),
            p.source.as_str(),
            p.apart.map(|apart| json::write(apart, style)),
        );
        let held = *seen.entry(key).or_insert(kept.len());
        match kept.get_mut(held) {
            Some(first) => {
                let both = [(first.hidden, &first.moved), (p.hidden, &p.moved)];
                (first.hidden, first.moved) = standing(both.into_iter());
                first.critical |= p.critical;
                first.also.push(p.import);
                first.of.extend(p.of);
            }
            None => kept.push(p),
        }
    }
    kept
}

/// `_panels`: the panel each test is listed under
fn panels<'a>(series: &[Charted<'a>]) -> HashMap<&'a str, String> {
    let mut of: IndexMap<&str, &str> = IndexMap::new();
    for s in series {
        of.entry(s.test).or_insert(s.panel.unwrap_or_default());
    }
    let mut size: HashMap<&str, usize> = HashMap::new();
    for &panel in of.values() {
        *size.entry(panel).or_default() += 1;
    }
    let mut named: HashMap<&str, String> = HashMap::new();
    of.into_iter()
        .map(|(test, panel)| {
            let alone = panel.is_empty() || size.get(panel).copied().unwrap_or_default() < 2;
            let listed = if alone {
                "Other".to_owned()
            } else {
                named
                    .entry(panel)
                    .or_insert_with(|| shown::panel(panel))
                    .clone()
            };
            (test, listed)
        })
        .collect()
}

/// `display_name` for every series: the nicknames are read once, however many series there are
struct Names<'a> {
    nicknames: Option<&'a Map>,
    shown: Option<&'a Map>,
    taken: HashSet<String>,
}

impl<'a> Names<'a> {
    fn new(nicknames: Option<&'a Map>, shown: Option<&'a Map>) -> Names<'a> {
        let values = nicknames.into_iter().flat_map(Map::values);
        let taken = values
            .filter_map(|v| shown::page_text(Some(v)))
            .map(shown::loose)
            .collect();
        Names {
            nicknames,
            shown,
            taken,
        }
    }

    fn of<'b>(&'b self, test: &'b str) -> &'b str {
        let held = |map: Option<&'a Map>| shown::page_text(map.and_then(|m| m.get(test)));
        held(self.nicknames)
            .or_else(|| held(self.shown).filter(|s| !self.taken.contains(&shown::loose(s))))
            .unwrap_or(test)
    }
}

/// The imports that brought a result, then those linked to it as the same
type Brought = (Vec<Rc<str>>, Vec<Rc<str>>);

/// The imports' names as a result's source says them
struct Sources<'a> {
    imports: Option<&'a Map>,
    named: HashMap<Rc<str>, Rc<str>>,
    /// The words made so far
    made: HashMap<Brought, Arc<str>>,
}

impl Sources<'_> {
    /// `sourceText` without its days
    fn named(&mut self, import: &Rc<str>) -> Rc<str> {
        if let Some(named) = self.named.get(import) {
            return named.clone();
        }
        let held = object(self.imports.and_then(|imports| imports.get(import)));
        let named: Rc<str> = held
            .map_or_else(String::new, |held| {
                let name = held.get("name").filter(|v| truthy(v)).map(py_str);
                let label = said_of(held.get("label"));
                match name {
                    Some(name) => format!("{name} ({label})"),
                    None => label,
                }
            })
            .into();
        self.named.insert(import.clone(), named.clone());
        named
    }

    /// `pointSources`: made and counted once for all that the same imports brought
    fn of(
        &mut self,
        import: &Rc<str>,
        also: &[Rc<str>],
        same: &[Value],
        room: &mut Room,
    ) -> Result<Arc<str>, LogicError> {
        let brought: Vec<Rc<str>> = std::iter::once(import).chain(also).cloned().collect();
        let mut linked: Vec<Rc<str>> = Vec::new();
        let mut seen: HashSet<Rc<str>> = HashSet::new();
        for same in same {
            let import: Rc<str> = object(Some(same))
                .and_then(|same| same.get("imp"))
                .map_or_else(|| "None".to_owned(), py_str)
                .into();
            if seen.insert(import.clone()) {
                linked.push(import);
            }
        }
        let key = (brought, linked);
        if let Some(made) = self.made.get(&key) {
            return Ok(made.clone());
        }
        let mut out: Vec<Rc<str>> = Vec::new();
        let mut said: HashSet<Rc<str>> = HashSet::new();
        let mut add = |text: Rc<str>, room: &mut Room| {
            if !text.is_empty() && !said.contains(&text) {
                room.take(text.len() + 2)?;
                said.insert(text.clone());
                out.push(text);
            }
            Ok::<(), LogicError>(())
        };
        for import in &key.0 {
            add(self.named(import), room)?;
        }
        for import in &key.1 {
            let named = self.named(import);
            if !named.is_empty() {
                add(format!("{named} (same result)").into(), room)?;
            }
        }
        let made: Arc<str> = out.join("; ").into();
        self.made.insert(key, made.clone());
        Ok(made)
    }
}

/// A flag as a chart says it
fn flag_said(flag: &str) -> Option<&'static str> {
    if strip(flag).is_empty() {
        return None;
    }
    let first = flag.chars().next().map(|c| c.to_ascii_uppercase());
    Some(match first {
        Some('H') => "high",
        Some('L') => "low",
        _ => "flagged",
    })
}

/// `ckPosStrip`: the range is the strip's middle half; past it, at the end beyond half a range again
fn placed(p: &Drawn<'_>) -> Option<f64> {
    let (v, lo, hi) = (p.v?, p.lo?, p.hi?);
    if hi <= lo {
        return None;
    }
    let along = (v - lo) / (hi - lo);
    // as Python's min and max take what is no number
    let along = if along < 1.5 { along } else { 1.5 };
    let along = if along > -0.5 { along } else { -0.5 };
    Some(0.25 + along / 2.0)
}

/// The lab series as `viewer` sees them, in the order the page lists them; empty with no lab results. Whether the
/// viewer may see the profile is the caller's to check. `new`: the imports new to them ([`new_to`]). `viewer.zone` is
/// the server's own where they have set none.
pub fn ready(
    records: &Assembled,
    viewer: &Viewer<'_>,
    new: &[i64],
    ctx: &Ctx<'_>,
) -> Result<Vec<Ready>, LogicError> {
    // settings saved under a lab's old name apply to it
    let settings = carried(viewer.settings.clone(), records.joined_names());
    let viewer = Viewer {
        settings: &settings,
        ..*viewer
    };
    drawn(records.records(), records.lab_ids(), &viewer, new, ctx)
}

/// A stored result with its range and flag (`applyRangeOverrides`), then its value without a unit of its own
/// (`saidApart`)
fn judge<'a>(point: &'a Point, own: &ranges::Matching<'_>) -> Drawn<'a> {
    let held = |n: usize| point.rest.get(n);
    let v = point.value.filter(|v| v.is_finite());
    let limit = |n| finite(held(n)).map_or(Value::Null, Value::Float);
    let (lo, hi) = (limit(2), limit(3));
    let text = match held(5) {
        None | Some(Value::Null) => String::new(),
        Some(text) => py_str(text),
    };
    let said = |n: usize| {
        held(n)
            .filter(|v| **v != Value::Null)
            .map_or_else(String::new, py_str)
    };
    let (flag, edge) = (said(4), said_of(held(7)));
    // judge takes a range from settings only where the report gives neither a range nor a flag
    let row = own.on(Date::parse(first(&point.t, 10)));
    let judged = ranges::judge(v, &lo, &hi, &flag, &text, row, &edge);
    let edge = if judged.source == ranges::Source::Report {
        edge
    } else {
        String::new()
    };
    let mut p = Drawn {
        at: &point.t,
        t: 0,
        v,
        lo: finite(Some(&judged.lo)),
        hi: finite(Some(&judged.hi)),
        flag: judged.flag,
        text,
        source: judged.source,
        critical: flagged_critical(&flag),
        edge,
        was: None,
        orig: None,
        import: "".into(),
        also: Vec::new(),
        of: Vec::new(),
        same: &[],
        apart: None,
        hidden: false,
        moved: None,
    };
    apart(&mut p);
    p
}

/// A value reported with a unit of its own, "37 Cel", as its number
fn apart(p: &mut Drawn<'_>) {
    let Some(v) = p.v else { return };
    let Some((value, unit)) = own_unit(&p.text) else {
        return;
    };
    if value_number_of(&p.text, DecimalComma::Unknown).is_some() {
        return;
    }
    let Some((bound, x, _)) = value_read(value) else {
        return;
    };
    if x == v {
        p.text = value.to_owned();
        return;
    }
    p.was = Some(format!("{value} {}", units::said(unit)));
    p.text = if bound.is_empty() {
        String::new()
    } else {
        bound + &short(v)
    };
}

/// `_prepared`: the records' lab series as steps 1 and 2 leave them, each result with its instant and import
fn prepared<'a>(
    records: &'a Records,
    lab_ids: &[Value],
    config: &ranges::Config,
    clocks: &mut Clocks<'_>,
) -> Vec<Charted<'a>> {
    let elsewhere = PutElsewhere::new(records, clocks);
    let mut out = Vec::new();
    for (i, series) in records.labs.iter().enumerate() {
        let name = match (&*series.name, series.rest.get("name")) {
            ("", Some(Value::Str(name))) => name,
            ("", _) => continue,
            (name, _) => name,
        };
        if series.rest.get("watch").is_some_and(truthy) {
            continue;
        }
        out.push(one_series(
            series, i, name, lab_ids, config, &elsewhere, clocks,
        ));
    }
    out
}

fn one_series<'a>(
    series: &'a Series,
    i: usize,
    name: &'a str,
    lab_ids: &[Value],
    config: &ranges::Config,
    elsewhere: &PutElsewhere<'_>,
    clocks: &mut Clocks<'_>,
) -> Charted<'a> {
    let rest = &series.rest;
    let marks = |key| object(rest.get(key));
    let (same, apart, flags) = (marks("same"), marks("apart"), marks("txtFlags"));
    let hidden = marks("unlisted");
    let hidden = |mark: &str| hidden.and_then(|h| h.get(mark)).is_some_and(truthy);
    let import: Rc<str> = rest
        .get("imp")
        .map_or_else(|| "None".to_owned(), py_str)
        .into();
    let of_import = import_of(rest.get("imp"));
    let of = units::test_of(series);
    let unit = series.unit.as_deref();
    let own = ranges::matching(config, &of, unit.unwrap_or_default());
    let mut points = Vec::with_capacity(series.points.len());
    for (n, point) in series.points.iter().enumerate() {
        let Some(t) = read_time(&point.t, &mut clocks.own, &mut clocks.machine) else {
            continue;
        };
        let mark = n.to_string();
        let mut p = judge(point, &own);
        p.t = t;
        p.import = import.clone();
        p.of = vec![(i, n)];
        p.same = list(same.and_then(|m| m.get(&mark)));
        p.apart = apart.and_then(|m| m.get(&mark));
        p.hidden = hidden(&mark);
        p.moved = elsewhere.moved(&of_import, name, t, clocks);
        points.push(p);
    }
    let mut texts = Vec::new();
    for (n, row) in list(rest.get("txt")).iter().enumerate() {
        let [Value::Str(at), said, ..] = list(Some(row)) else {
            continue;
        };
        let Some(t) = read_time(at, &mut clocks.own, &mut clocks.machine) else {
            continue;
        };
        let said = match said {
            Value::Null => continue,
            said => py_str(said),
        };
        let said = strip(&said);
        if said.is_empty() {
            continue;
        }
        let flagged = object(flags.and_then(|f| f.get(&n.to_string())));
        let held = |key| flagged.and_then(|f| f.get(key));
        texts.push(Worded {
            at,
            t,
            said: said.to_owned(),
            flag: said_of(held("flag")),
            range: said_of(held("range")),
            unknown: held("unknown").is_some_and(truthy),
            other: held("other").is_some_and(truthy),
            import: import.clone(),
            hidden: hidden(&format!("t{n}")),
            moved: elsewhere.moved(&of_import, name, t, clocks),
        });
    }
    let keys = list(lab_ids.get(i))
        .iter()
        .filter_map(|ident| key_of(list(Some(ident))));
    let mut keys: Vec<String> = keys.collect();
    if keys.is_empty() {
        // a series with no note of what it was saved as: found by what it is now
        let text = |t: &str| Value::Str(t.to_owned());
        let ident = [
            text(name),
            text(""),
            text(unit.unwrap_or_default()),
            text(""),
        ];
        keys.extend(key_of(&ident));
    }
    let more = keys.split_off(keys.len().min(1));
    let code = match rest.get("loinc").filter(|v| truthy(v)) {
        Some(code) => py_str(code),
        None => loinc_in(text_at(rest, "key").unwrap_or_default()).to_owned(),
    };
    let join = match list(rest.get("join")) {
        [to, factor, ..] => Some((to, factor)),
        _ => None,
    };
    Charted {
        labs: vec![i],
        test: name,
        of,
        code: strip(&code).to_owned(),
        unit: unit.map(str::to_owned),
        uk: text_at(rest, "uk"),
        panel: text_at(rest, "panel"),
        own: keys,
        more,
        conv: rest.get("conv").unwrap_or(&NULL),
        join,
        alias: rest.get(units::ALIAS),
        converted: false,
        points,
        texts,
    }
}

/// `applyUnits`: the person's choice of unit, then each series left in another unit than its test's first
fn in_units(series: &mut [Charted<'_>], prefs: &Value, room: &mut Room) -> Result<(), LogicError> {
    for s in series.iter_mut() {
        if let Some((to, a, b)) = units::choose(s.conv, prefs) {
            convert(s, &to, a, b, room)?;
        }
    }
    let mut first: HashMap<&str, usize> = HashMap::new();
    for (at, s) in series.iter().enumerate() {
        if !s.points.is_empty() && s.unit.is_some() {
            first.entry(s.test).or_insert(at);
        }
    }
    for at in 0..series.len() {
        let Some(s) = series.get(at) else { continue };
        let Some((join_to, factor)) = s.join.filter(|_| !s.converted) else {
            continue;
        };
        let to = first.get(s.test).filter(|&&to| to != at);
        let Some(to) = to.and_then(|&to| series.get(to)).filter(|to| !to.converted) else {
            continue;
        };
        let (Value::Str(join_to), Some(factor)) = (join_to, finite(Some(factor))) else {
            continue;
        };
        if to.unit.as_deref() != Some(join_to.as_str()) || factor <= 0.0 {
            continue;
        }
        if let Some(s) = series.get_mut(at) {
            convert(s, join_to, factor, 0.0, room)?;
        }
    }
    Ok(())
}

/// [`ready`] of records as the page is given them, their settings already carried. `lab_ids`: for each of the records'
/// "labs", what each of its labs was saved as. `ctx.zone` is the machine's.
pub fn drawn(
    records: &Records,
    lab_ids: &[Value],
    viewer: &Viewer<'_>,
    new: &[i64],
    ctx: &Ctx<'_>,
) -> Result<Vec<Ready>, LogicError> {
    let mut clocks = Clocks {
        own: Clock::new(viewer.zone),
        machine: Clock::new(ctx.zone),
    };
    let mut room = Room(COPIED_MOST);
    let config = ranges::config(viewer.settings);
    let mut series = prepared(records, lab_ids, &config, &mut clocks);
    let prefs = viewer.settings.get("units").unwrap_or(&NULL);
    in_units(&mut series, prefs, &mut room)?;
    for s in &mut series {
        s.unit = Some(units::said(s.unit.as_deref().unwrap_or_default()));
    }
    words(&mut series);
    let series = joined(series);
    let panels = panels(&series);
    let names = Names::new(
        object(viewer.settings.get("labNicknames")),
        object(records.rest.get("labNames")),
    );
    let mut sources = Sources {
        imports: object(records.rest.get("imports")),
        named: HashMap::new(),
        made: HashMap::new(),
    };
    let new: HashSet<String> = new.iter().map(i64::to_string).collect();
    // one with no time that can be read is on no page
    let series: Vec<_> = series
        .into_iter()
        .filter(|s| !s.points.is_empty() || !s.texts.is_empty())
        .collect();
    let mut held: HashMap<&str, usize> = HashMap::new();
    for s in &series {
        let keys: BTreeSet<&str> = s.own.iter().chain(&s.more).map(String::as_str).collect();
        for key in keys {
            *held.entry(key).or_default() += 1;
        }
    }
    // each series' own key: the first of its labs' that no other one holds, else the first
    let keys: Vec<String> = series
        .iter()
        .map(|s| {
            let mine = s.own.iter().filter(|k| held.get(k.as_str()) == Some(&1));
            mine.min()
                .or_else(|| s.own.iter().min())
                .cloned()
                .unwrap_or_default()
        })
        .collect();
    let mut out = Vec::with_capacity(series.len());
    for (s, key) in series.into_iter().zip(keys) {
        let name = names.of(s.test).to_owned();
        let panel = panels.get(s.test).cloned().unwrap_or_default();
        room.take(name.len() + panel.len())?;
        let mut points = Vec::with_capacity(s.points.len());
        for p in s.points {
            points.push(ReadyPoint {
                day: clocks.day(p.t),
                said: match (&*p.text, p.v) {
                    ("", None) => String::new(),
                    ("", Some(v)) => short(v),
                    (text, _) => text.to_owned(),
                },
                range_said: range_words(&p).map(|words| match p.source {
                    ranges::Source::Settings => words + " (range from settings)",
                    ranges::Source::Report => words,
                }),
                flag: flag_said(p.flag.as_str()),
                place: placed(&p),
                source: sources.of(&p.import, &p.also, p.same, &mut room)?,
                new: new.contains(&*p.import),
                decimals: decimals_of(&p.text)
                    .unwrap_or_else(|| p.v.and_then(|v| decimals_of(&js_number(v))).unwrap_or(0)),
                t: p.t,
                value: p.v,
                low: p.lo,
                high: p.hi,
                reported: p.orig.or(p.was),
                hidden: p.hidden,
                moved: p.moved,
                critical: p.critical,
                copies: p.of,
            });
        }
        let mut texts = Vec::with_capacity(s.texts.len());
        for p in s.texts {
            let source = sources.of(&p.import, &[], &[], &mut room)?;
            texts.push(ReadyText {
                t: p.t,
                day: clocks.day(p.t),
                said: p.said,
                flag: flag_said(&p.flag),
                range_said: Some(p.range).filter(|r| !r.is_empty()),
                unknown: p.unknown,
                other: p.other,
                source,
                new: new.contains(&*p.import),
                hidden: p.hidden,
                moved: p.moved,
            });
        }
        let keys: BTreeSet<String> = s.own.into_iter().chain(s.more).collect();
        out.push(Ready {
            key,
            name,
            panel,
            unit: s.unit.unwrap_or_default(),
            points,
            texts,
            keys: keys.into_iter().collect(),
            recorded: s.test.to_owned(),
            code: s.code,
            labs: s.labs,
            test: s.of,
        });
    }
    Ok(out)
}

/// The series that `key` opens: the one whose own key it is, else the first that holds it, else the first with that
/// test, code and unit from another importer
pub fn find<'a>(series: &'a [Ready], key: &str) -> Option<&'a Ready> {
    let test = |key: &str| key.chars().take(TEST).collect::<String>();
    let wanted = test(key);
    series
        .iter()
        .find(|s| s.key == key)
        .or_else(|| series.iter().find(|s| s.keys.iter().any(|k| k == key)))
        .or_else(|| {
            series
                .iter()
                .find(|s| s.keys.iter().any(|k| test(k) == wanted))
        })
}
