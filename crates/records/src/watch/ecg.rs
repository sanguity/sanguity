//! ECG recordings and irregular rhythm notifications from a watch, read into one shape, so that the same recording
//! gives the same event whichever way it came. What the device said only: nothing here reads or judges a trace.
//!
//! An event is an object as a watch summary's "ecg" list holds it. The samples are kept apart from it, as a
//! [`Wave`], and a recording's file is the wave's JSON, gzipped ([`pack`]).

use std::fmt;
use std::io::{Read as _, Write as _};

use flate2::read::MultiGzDecoder;
use flate2::{Compression, GzBuilder};
use indexmap::IndexMap;
use pycompat::csv::{Reader, Row};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Key, Object, Options, Style, Value};
use pycompat::number::{parse_float, round_to};
use pycompat::text::{decimal, first, is_space, join_words, lower, strip};
use sha2::{Digest, Sha256};

use crate::import::{Budget, Open, Refusal, Rel, Stop};

/// Samples of one recording; a file with more is cut there
pub const MAX_SAMPLES: usize = 200_000;
/// Of one file of an export's recordings
pub const MAX_FILE_BYTES: u64 = 8 * 1024 * 1024;
/// Samples of all the recordings of one upload
pub const MAX_UPLOAD_SAMPLES: usize = 60_000_000;
/// Bytes of all the recordings of one upload, packed: for who packs them
pub const MAX_UPLOAD_PACKED: usize = 128 * 1024 * 1024;
/// A waveform's JSON, unpacked, at most: a sample is at most 24 characters and its comma. What [`unpack`] is usually
/// given.
pub const MAX_UNPACKED: usize = MAX_SAMPLES * 25 + 10_000;
/// Commas of a waveform's JSON beside those between its samples, at most
const OTHER_COMMAS: usize = 16;
/// The type of an Apple export's notification record
pub const IRREGULAR: &str = "HKCategoryTypeIdentifierIrregularHeartRhythmEvent";

const EXPORT_DIR: &str = "electrocardiograms";
/// Apple's header lines, in its order
const CSV_FIELDS: [&str; 10] = [
    "name",
    "date of birth",
    "recorded date",
    "classification",
    "symptoms",
    "software version",
    "device",
    "sample rate",
    "lead",
    "unit",
];
/// Header lines of a file, at most
const MAX_HEADER: usize = 30;
const LIMIT_EXACT: f64 = 1e15;

/// A number as a wave holds it: a whole one and one with a point are written apart
#[derive(Clone, Copy, PartialEq)]
pub enum Number {
    Int(i64),
    Float(f64),
}

impl Number {
    /// To 3 decimals, a whole one without its point; one of 1e15 or more stays a float
    pub fn compact(x: f64) -> Number {
        let x = round_to(x, 3);
        if x.abs() < LIMIT_EXACT && x == x.trunc() {
            // a whole number under 1e15: the cast is exact
            Number::Int(x as i64)
        } else {
            Number::Float(x)
        }
    }

    fn to_value(self) -> Value {
        match self {
            Number::Int(n) => Value::Int(Int::Small(n)),
            Number::Float(x) => Value::Float(x),
        }
    }

    fn of(v: &Value) -> Option<Number> {
        match v {
            Value::Int(Int::Small(n)) => Some(Number::Int(*n)),
            Value::Int(big) => big.to_f64().map(Number::Float),
            Value::Float(x) | Value::Decimal(x, _) => Some(Number::Float(*x)),
            _ => None,
        }
        .filter(|n| !matches!(n, Number::Float(x) if !x.is_finite()))
    }
}

impl fmt::Debug for Number {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Number")
    }
}

/// One recording's samples, in µV, under the key of its event
#[derive(Clone, PartialEq)]
pub struct Wave {
    pub key: String,
    /// In hertz; none is written as null
    pub rate: Option<Number>,
    /// None where the wave has no "lead", `Some(None)` where it is written as null
    pub lead: Option<Option<String>>,
    values: Vec<f64>,
    /// The places, in order, of the floats that have no fraction: every other sample without one is a whole number
    pointed: Vec<usize>,
}

impl fmt::Debug for Wave {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Wave")
    }
}

impl Wave {
    pub fn new(
        key: String,
        rate: Option<Number>,
        lead: Option<Option<String>>,
        samples: impl IntoIterator<Item = Number>,
    ) -> Wave {
        let samples = samples.into_iter();
        let mut wave = Wave {
            key,
            rate,
            lead,
            values: Vec::with_capacity(samples.size_hint().0),
            pointed: Vec::new(),
        };
        for sample in samples {
            let value = match sample {
                // a wave's whole numbers are far under 2^53, where this is exact
                Number::Int(n) => n as f64,
                Number::Float(x) => {
                    if x == x.trunc() && x.abs() < LIMIT_EXACT {
                        wave.pointed.push(wave.values.len());
                    }
                    x
                }
            };
            wave.values.push(value);
        }
        // one is kept as long as its recording, with no room to spare
        wave.values.shrink_to_fit();
        wave.pointed.shrink_to_fit();
        wave
    }

    /// What its samples take
    pub(crate) fn bytes(&self) -> usize {
        self.values.capacity() * size_of::<f64>() + self.pointed.capacity() * size_of::<usize>()
    }

    pub fn len(&self) -> usize {
        self.values.len()
    }

    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }

    pub fn samples(&self) -> impl Iterator<Item = Number> + '_ {
        self.values.iter().enumerate().map(|(at, &x)| {
            let whole = x == x.trunc() && x.abs() < LIMIT_EXACT;
            if whole && self.pointed.binary_search(&at).is_err() {
                Number::Int(x as i64)
            } else {
                Number::Float(x)
            }
        })
    }

    /// As a watch summary's "ecg_waves" holds it
    pub fn to_value(&self) -> Value {
        let mut out = Object::new();
        put(&mut out, "key", Value::Str(self.key.clone()));
        put(
            &mut out,
            "rate",
            self.rate.map_or(Value::Null, Number::to_value),
        );
        put(&mut out, "unit", Value::Str("µV".to_owned()));
        if let Some(lead) = &self.lead {
            put(
                &mut out,
                "lead",
                lead.clone().map_or(Value::Null, Value::Str),
            );
        }
        let samples = self.samples().map(Number::to_value).collect();
        put(&mut out, "samples", Value::Array(samples));
        Value::Object(out)
    }
}

/// One recording: its event, and its samples where it has any
#[derive(Clone)]
pub struct Ecg {
    pub event: Value,
    pub wave: Option<Wave>,
}

impl fmt::Debug for Ecg {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Ecg")
    }
}

/// What the recordings of an uploaded export give
#[derive(Default)]
pub struct Export {
    pub events: Vec<Value>,
    pub waves: Vec<Wave>,
    /// The files read, and those that couldn't be
    pub read: Vec<Rel>,
    pub unread: Vec<Rel>,
    pub warnings: Vec<String>,
}

impl fmt::Debug for Export {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Export")
    }
}

fn put(object: &mut Object, key: &str, value: Value) {
    object.insert(Key::from(key.to_owned()), value);
}

/// The digits at the start of `s`, each with its value, at most `most`
fn digits(s: &str, most: usize) -> (Vec<(char, u8)>, &str) {
    let mut out = Vec::new();
    let mut rest = s.chars();
    let mut after = s;
    while out.len() < most {
        let Some(c) = rest.next() else { break };
        let Some(value) = decimal(c) else { break };
        out.push((c, value));
        after = rest.as_str();
    }
    (out, after)
}

fn number_of(digits: &[(char, u8)]) -> u32 {
    digits.iter().fold(0, |n, &(_, d)| n * 10 + u32::from(d))
}

/// A field of one or two digits as Python's `strptime` takes it: `two` says whether a pair is one of its forms, `one`
/// whether a single digit is
fn field(
    s: &str,
    two: impl Fn(char, char) -> bool,
    one: impl Fn(char) -> bool,
) -> Option<(u32, &str)> {
    let (found, rest) = digits(s, 2);
    let ok = match found.as_slice() {
        [(a, _), (b, _)] => two(*a, *b),
        [(a, _)] => one(*a),
        _ => false,
    };
    ok.then(|| (number_of(&found), rest))
}

fn month_or_hour_of_12(s: &str) -> Option<(u32, &str)> {
    field(
        s,
        |a, b| (a == '1' && ('0'..='2').contains(&b)) || (a == '0' && ('1'..='9').contains(&b)),
        |a| ('1'..='9').contains(&a),
    )
}

fn literal(s: &str, c: char) -> Option<&str> {
    s.strip_prefix(c)
}

/// An offset as `%z` takes it: `+hh:mm`, `+hhmm`, with seconds and a fraction after, or `Z`
fn zone(s: &str) -> Option<Offset> {
    if s == "Z" {
        return Some(Offset(0, 0));
    }
    let sign = match s.chars().next()? {
        '+' => 1,
        '-' => -1,
        _ => return None,
    };
    let (hours, rest) = digits(s.get(1..)?, 2);
    let colon = rest.starts_with(':');
    let rest = rest.strip_prefix(':').unwrap_or(rest);
    let (minutes, mut rest) = digits(rest, 2);
    let sixty =
        |d: &[(char, u8)]| d.len() == 2 && d.first().is_some_and(|d| d.0 <= '5' && d.0.is_ascii());
    if hours.len() != 2 || !sixty(&minutes) {
        return None;
    }
    let mut seconds = 0;
    let mut micro = 0;
    if !rest.is_empty() {
        // the colon before the seconds is there just where the one before the minutes is
        if rest.starts_with(':') != colon {
            return None;
        }
        rest = rest.strip_prefix(':').unwrap_or(rest);
        let (found, after) = digits(rest, 2);
        if !sixty(&found) {
            return None;
        }
        seconds = number_of(&found);
        if let Some(fraction) = after.strip_prefix('.') {
            let (found, after) = digits(fraction, 6);
            if found.is_empty() || !after.is_empty() {
                return None;
            }
            let short = u32::try_from(6 - found.len()).ok()?;
            micro = number_of(&found) * 10_u32.pow(short);
        } else if !after.is_empty() {
            return None;
        }
    }
    let total =
        i32::try_from(number_of(&hours) * 3600 + number_of(&minutes) * 60 + seconds).ok()?;
    let micro = i32::try_from(micro).ok()?;
    (total < 86_400).then_some(Offset(sign * total, sign * micro))
}

/// `strptime(s, "%Y-%m-%d %H:%M:%S %z")`, or with `halves` `"%Y-%m-%d %I:%M:%S %p %z"`, of a text whose spaces are
/// single
pub(crate) fn strptime(s: &str, halves: bool) -> Option<DateTime> {
    let (year, rest) = digits(s, 4);
    if year.len() != 4 {
        return None;
    }
    let (month, rest) = month_or_hour_of_12(literal(rest, '-')?)?;
    let rest = literal(rest, '-')?;
    let (day, rest) = match rest.strip_prefix(' ') {
        Some(rest) => field(rest, |_, _| false, |a| ('1'..='9').contains(&a))?,
        None => field(
            rest,
            |a, b| {
                (a == '3' && (b == '0' || b == '1'))
                    || a == '1'
                    || a == '2'
                    || (a == '0' && ('1'..='9').contains(&b))
            },
            |a| ('1'..='9').contains(&a),
        )?,
    };
    let rest = literal(rest, ' ')?;
    let (mut hour, rest) = if halves {
        month_or_hour_of_12(rest)?
    } else {
        field(
            rest,
            |a, b| a == '0' || a == '1' || (a == '2' && ('0'..='3').contains(&b)),
            |_| true,
        )?
    };
    let sixty = |a: char| a.is_ascii() && a <= '5';
    let (minute, rest) = field(literal(rest, ':')?, |a, _| sixty(a), |_| true)?;
    let (second, rest) = field(literal(rest, ':')?, |a, _| sixty(a), |_| true)?;
    let mut rest = literal(rest, ' ')?;
    if halves {
        let half = rest.get(..2)?;
        let after_noon = if half.eq_ignore_ascii_case("pm") {
            12
        } else if half.eq_ignore_ascii_case("am") {
            0
        } else {
            return None;
        };
        hour = hour % 12 + after_noon;
        rest = literal(rest.get(2..)?, ' ')?;
    }
    let date = Date::parse(&format!("{:04}-{month:02}-{day:02}", number_of(&year)))?;
    Some(DateTime {
        date,
        hour: u8::try_from(hour).ok()?,
        minute: u8::try_from(minute).ok()?,
        second: u8::try_from(second).ok()?,
        micro: 0,
        offset: Some(zone(rest)?),
    })
}

/// "2026-10-03 08:15:00 -0400", or ISO 8601 with an offset, as a time with its offset. None in year 1 or 9999 too,
/// which an offset can carry past the calendar's edge in UTC.
pub fn when(s: &str) -> Option<DateTime> {
    let s = join_words(&s.replace('\u{202f}', " "));
    let t = strptime(&s, false)
        .or_else(|| strptime(&s, true))
        .or_else(|| DateTime::parse(&s.replace('Z', "+00:00")))?;
    (t.offset.is_some() && t.date.year > 1 && t.date.year < 9999).then_some(t)
}

/// The stable key of a recording (`kind` "ecg") or a notification ("rhythm") that starts at `start`; None for a time
/// without an offset
pub fn key(kind: &str, start: &DateTime) -> Option<String> {
    let utc = start.to_utc()?.without_micros().isoformat();
    let hash = Sha256::digest(format!("{kind}|{utc}"));
    let hex: String = hash.iter().take(8).map(|b| format!("{b:02x}")).collect();
    Some(format!("{kind}:{hex}"))
}

/// A source's own words, as one line of at most `n` characters
fn words(text: Option<&str>, n: usize) -> String {
    first(&join_words(text.unwrap_or_default()), n).to_owned()
}

/// An event's object: its key, type, start and end, then the fields that say something
fn event(
    kind: &str,
    start: &DateTime,
    end: Option<&DateTime>,
    fields: Vec<(&str, Value)>,
) -> Option<Object> {
    let mut out = Object::new();
    let short = if kind == "ecg" { "ecg" } else { "rhythm" };
    put(&mut out, "key", Value::Str(key(short, start)?));
    put(&mut out, "type", Value::Str(kind.to_owned()));
    let from = start.to_utc()?;
    put(&mut out, "start", Value::Str(from.isoformat()));
    let order = |t: &DateTime| (t.date.ordinal(), t.hour, t.minute, t.second, t.micro);
    if let Some(end) = end.and_then(DateTime::to_utc)
        && order(&end) >= order(&from)
    {
        put(&mut out, "end", Value::Str(end.isoformat()));
    }
    for (name, value) in fields {
        let silent =
            matches!(&value, Value::Null) || matches!(&value, Value::Str(s) if s.is_empty());
        if !silent {
            put(&mut out, name, value);
        }
    }
    Some(out)
}

/// `start + timedelta(seconds=seconds)`; None past the calendar's end, where Python raises
fn later(start: &DateTime, seconds: f64) -> Option<DateTime> {
    const DAY: i64 = 86_400_000_000;
    // far past the calendar's 3.2e11 seconds, and small enough that the microseconds fit
    if !(0.0..1e12).contains(&seconds) {
        return None;
    }
    let whole = seconds.trunc();
    let fraction = round_to((seconds - whole) * 1e6, 0);
    let clock =
        i64::from(start.hour) * 3600 + i64::from(start.minute) * 60 + i64::from(start.second);
    let micros =
        clock * 1_000_000 + i64::from(start.micro) + whole as i64 * 1_000_000 + fraction as i64;
    let date = Date::from_ordinal(start.date.ordinal() + micros.div_euclid(DAY))?;
    let within = micros.rem_euclid(DAY);
    let second = within / 1_000_000;
    Some(DateTime {
        date,
        hour: u8::try_from(second / 3600).ok()?,
        minute: u8::try_from(second / 60 % 60).ok()?,
        second: u8::try_from(second % 60).ok()?,
        micro: u32::try_from(within % 1_000_000).ok()?,
        offset: start.offset,
    })
}

/// What an export's file says of a recording besides its samples
struct Said {
    classification: String,
    symptoms: String,
    software: String,
    device: String,
    lead: String,
}

/// The recording of `samples`, in a unit of `factor` µV
fn recording(
    start: &DateTime,
    samples: Vec<f64>,
    rate: Option<f64>,
    factor: f64,
    said: Said,
) -> Option<Ecg> {
    // one finite in its unit and infinite in µV is left out
    let samples: Vec<Number> = samples
        .into_iter()
        .take(MAX_SAMPLES)
        .map(|v| v * factor)
        .filter(|v| v.abs() != f64::INFINITY)
        .map(Number::compact)
        .collect();
    let count = samples.len();
    let end = rate
        .filter(|&rate| count > 0 && rate > 0.0)
        .and_then(|rate| later(start, count as f64 / rate));
    let rate = rate.filter(|&rate| rate != 0.0).map(Number::compact);
    let some = |n: usize| i64::try_from(n).ok().filter(|&n| n > 0);
    let unit = if count > 0 { "µV" } else { "" };
    let fields = vec![
        ("rate", rate.map_or(Value::Null, Number::to_value)),
        (
            "samples",
            some(count).map_or(Value::Null, |n| Value::Int(Int::Small(n))),
        ),
        ("unit", Value::Str(unit.to_owned())),
        ("classification", Value::Str(said.classification)),
        ("symptoms", Value::Str(said.symptoms)),
        ("software", Value::Str(said.software)),
        ("device", Value::Str(said.device)),
        ("lead", Value::Str(said.lead.clone())),
        ("via", Value::Str("Apple Health export".to_owned())),
    ];
    let mut event = event("ecg", start, end.as_ref(), fields)?;
    let wave = match event.get("key") {
        Some(Value::Str(key)) if count > 0 => {
            let lead = Some(said.lead).filter(|l| !l.is_empty()).map(Some);
            Some(Wave::new(key.clone(), rate, lead, samples))
        }
        _ => None,
    };
    if wave.is_some() {
        put(&mut event, "wave", Value::Bool(true));
    }
    Some(Ecg {
        event: Value::Object(event),
        wave,
    })
}

/// A cell as a number that is neither infinite nor no number
fn number(cell: &str) -> Option<f64> {
    parse_float(cell).filter(|v| v.is_finite())
}

/// A unit of a recording, in µV
fn volts(unit: &str) -> Option<f64> {
    match unit {
        "mcv" | "µv" | "μv" | "uv" | "microvolts" => Some(1.0),
        "mv" => Some(1000.0),
        "v" => Some(1_000_000.0),
        _ => None,
    }
}

/// One file of an export's electrocardiograms folder. Its name and birth date lines are read past: nothing of them is
/// in what comes back. None when it isn't one: no date it can read, or a header that
/// doesn't end.
pub fn from_csv(text: &str) -> Option<Ecg> {
    let mut rows = Reader::new(text.trim_start_matches('\u{feff}'), ',');
    let mut row = Row::default();
    let mut head: Vec<(String, String)> = Vec::new();
    let mut samples: Vec<f64> = Vec::new();
    while rows.read(&mut row, usize::MAX).ok()? {
        let cells = || row.iter().map(strip);
        if cells().all(str::is_empty) {
            if head.is_empty() {
                continue;
            }
            break; // the blank line after the header
        }
        let opening = cells().next().unwrap_or_default();
        if !head.is_empty()
            && let Some(sample) = number(opening)
        {
            samples.push(sample);
            break;
        }
        let rest: Vec<&str> = cells().skip(1).filter(|c| !c.is_empty()).collect();
        head.push((lower(opening), rest.join(",")));
        if head.len() > MAX_HEADER {
            return None;
        }
    }
    // (past the most samples only the next row is read, as 0.4.2 does)
    while rows.read(&mut row, usize::MAX).ok()? {
        if samples.len() >= MAX_SAMPLES {
            break;
        }
        if let Some(sample) = row.get(0).and_then(|c| number(strip(c))) {
            samples.push(sample);
        }
    }
    let mut named: IndexMap<&str, &str> = IndexMap::new();
    for (name, value) in &head {
        if CSV_FIELDS.contains(&name.as_str()) {
            named.insert(name, value);
        }
    }
    // another language's names: Apple's order
    if !named.contains_key("recorded date") && head.len() >= CSV_FIELDS.len() {
        named = CSV_FIELDS
            .into_iter()
            .zip(head.iter().map(|(_, value)| value.as_str()))
            .collect();
    }
    let get = |name: &str| named.get(name).copied();
    let start = when(get("recorded date")?)?;
    let rate: String = get("sample rate")
        .unwrap_or_default()
        .trim_start_matches(is_space)
        .chars()
        .take_while(|&c| c == '.' || decimal(c).is_some())
        .collect();
    let unit = get("unit").filter(|u| !u.is_empty()).unwrap_or("µV");
    let factor = volts(&lower(strip(unit)));
    if factor.is_none() {
        samples.clear();
    }
    let said = Said {
        classification: words(get("classification"), 200),
        symptoms: words(get("symptoms"), 500),
        software: words(get("software version"), 200),
        device: words(get("device"), 200),
        lead: words(get("lead"), 200),
    };
    recording(&start, samples, number(&rate), factor.unwrap_or(1.0), said)
}

/// A file of the export's electrocardiograms folder, by its path
fn is_recording(rel: &str) -> bool {
    let lower = lower(rel);
    lower.ends_with(".csv") && lower.rsplit('/').skip(1).any(|folder| folder == EXPORT_DIR)
}

/// The file's bytes, at most [`MAX_FILE_BYTES`] of them; None for one that can't be read or is larger
fn bytes(file: &dyn Open) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let opened = file.open().ok()?;
    opened.take(MAX_FILE_BYTES + 1).read_to_end(&mut out).ok()?;
    (u64::try_from(out.len()).ok()? <= MAX_FILE_BYTES).then_some(out)
}

/// The recordings of an uploaded export, its files in the order of their paths. Refused past
/// [`MAX_UPLOAD_SAMPLES`] samples, or what the budget holds.
pub fn from_export<'a>(
    files: impl IntoIterator<Item = (&'a Rel, &'a dyn Open)>,
    budget: &mut Budget,
) -> Result<Export, Stop> {
    gather(files, budget, MAX_UPLOAD_SAMPLES)
}

/// [`from_export`], refused past `most` samples
fn gather<'a>(
    files: impl IntoIterator<Item = (&'a Rel, &'a dyn Open)>,
    budget: &mut Budget,
    most: usize,
) -> Result<Export, Stop> {
    let mut wanted: Vec<(&Rel, &dyn Open)> = files
        .into_iter()
        .filter(|(rel, _)| is_recording(rel))
        .collect();
    wanted.sort_by(|a, b| a.0.cmp(b.0));
    let mut out = Export::default();
    let mut events: IndexMap<String, Value> = IndexMap::new();
    let mut waves: IndexMap<String, Wave> = IndexMap::new();
    let mut samples = 0_usize;
    for (rel, file) in wanted {
        let read = match bytes(file) {
            Some(raw) => {
                budget.hold(raw.len())?;
                let read = std::str::from_utf8(&raw).ok().and_then(from_csv);
                budget.release(raw.len());
                read
            }
            None => None,
        };
        let Some(Ecg { event, wave }) = read else {
            out.unread.push(rel.clone());
            continue;
        };
        out.read.push(rel.clone());
        let key = match &event {
            Value::Object(o) => match o.get("key") {
                Some(Value::Str(key)) => key.clone(),
                _ => continue,
            },
            _ => continue,
        };
        events.insert(key.clone(), event);
        if let Some(wave) = wave {
            // a recording read again takes the place of the one before
            let replaced = waves.get(&key).map_or(0, Wave::len);
            samples = samples.saturating_sub(replaced).saturating_add(wave.len());
            if samples > most {
                return Err(Refusal::OverLimit.into());
            }
            budget.hold(wave.len() * size_of::<f64>())?;
            if let Some(before) = waves.insert(key, wave) {
                budget.release(before.len() * size_of::<f64>());
            }
        }
    }
    let bad = out.unread.len();
    if bad > 0 {
        let (s, were) = if bad == 1 {
            ("", "it was")
        } else {
            ("s", "they were")
        };
        out.warnings.push(format!(
            "{bad} ECG file{s} in the export couldn't be read, so {were} left out."
        ));
    }
    out.events = events.into_values().collect();
    out.waves = waves.into_values().collect();
    Ok(out)
}

/// An export.xml `<Record>` of an irregular rhythm notification, by its attributes, as an event; None for any other
pub fn from_record<'a>(
    get: impl Fn(&str) -> Option<&'a str>,
    parse_time: fn(&str) -> Option<DateTime>,
) -> Option<Value> {
    let start = get("startDate").and_then(parse_time)?;
    if get("type") != Some(IRREGULAR) {
        return None;
    }
    let end = get("endDate").and_then(parse_time);
    let fields = vec![
        ("device", Value::Str(words(get("sourceName"), 200))),
        ("via", Value::Str("Apple Health export".to_owned())),
    ];
    event("irregular_rhythm", &start, end.as_ref(), fields).map(Value::Object)
}

/// Whether the key is a recording's: `ecg:` and 16 hex digits
pub(crate) fn is_recording_key(key: &str) -> bool {
    key.strip_prefix("ecg:").is_some_and(|hex| {
        hex.len() == 16 && hex.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
    })
}

/// `^(ecg|rhythm):([0-9a-f]{16})$`, as Python matches it: a line feed may follow
fn is_key(key: &str) -> bool {
    let key = key.strip_suffix('\n').unwrap_or(key);
    let hex = key
        .strip_prefix("ecg:")
        .or_else(|| key.strip_prefix("rhythm:"));
    hex.is_some_and(|h| h.len() == 16 && h.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
}

/// Two "ecg" lists laid together by key: `high`'s fields win, and each event keeps what only `low` had. Sorted by
/// start.
pub fn merge(low: &[Value], high: &[Value]) -> Vec<Value> {
    let mut out: IndexMap<&str, Object> = IndexMap::new();
    for item in low.iter().chain(high) {
        let Value::Object(fields) = item else {
            continue;
        };
        let Some(Value::Str(key)) = fields.get("key") else {
            continue;
        };
        if !is_key(key) {
            continue;
        }
        let held = out.entry(key).or_default();
        for (name, value) in fields.iter() {
            held.insert(name.clone(), value.clone());
        }
    }
    let mut out: Vec<(String, &str, Object)> = out
        .into_iter()
        .map(|(key, fields)| {
            let start = json::py_str(fields.get("start").unwrap_or(&Value::Null));
            (start, key, fields)
        })
        .collect();
    out.sort_by(|a, b| (&a.0, a.1).cmp(&(&b.0, b.1)));
    out.into_iter().map(|(_, _, o)| Value::Object(o)).collect()
}

/// A waveform as the bytes of its file: gzipped JSON, which the caller seals
pub fn pack(wave: &Wave) -> Vec<u8> {
    pack_value(&wave.to_value())
}

/// [`pack`] of a recording held as a watch summary's "ecg_waves" holds it
pub(crate) fn pack_value(wave: &Value) -> Vec<u8> {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    let text = json::write(wave, style);
    // Python's header: no time, level 9, written on Unix
    let mut encoder = GzBuilder::new()
        .mtime(0)
        .operating_system(3)
        .write(Vec::new(), Compression::best());
    // writing into a list doesn't fail
    match encoder.write_all(text.as_bytes()) {
        Ok(()) => encoder.finish().unwrap_or_default(),
        Err(_) => Vec::new(),
    }
}

/// Why the bytes of a recording's file aren't a waveform
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unpack {
    /// Not whole gzip, or not JSON inside
    Damaged,
    /// It unpacks to more than was asked for
    TooMuch,
    /// JSON of another shape
    NotAWave,
}

/// The commas of a JSON text that are outside its strings: a list or object has one fewer than it holds, so they bound
/// how many values reading it makes
fn commas(text: &str) -> usize {
    let (mut found, mut quoted, mut escaped) = (0, false, false);
    for byte in text.bytes() {
        match byte {
            _ if escaped => escaped = false,
            b'\\' if quoted => escaped = true,
            b'"' => quoted = !quoted,
            b',' if !quoted => found += 1,
            _ => {}
        }
    }
    found
}

/// The waveform in the bytes of a recording's file; what unpacks to more than `most` bytes is found without
/// unpacking the rest, and more than [`MAX_SAMPLES`] samples without making a value of each
pub fn unpack(raw: &[u8], most: usize) -> Result<Wave, Unpack> {
    let mut text = Vec::new();
    let limit = u64::try_from(most).unwrap_or(u64::MAX).saturating_add(1);
    MultiGzDecoder::new(raw)
        .take(limit)
        .read_to_end(&mut text)
        .map_err(|_| Unpack::Damaged)?;
    if text.len() > most {
        return Err(Unpack::TooMuch);
    }
    let text = std::str::from_utf8(&text).map_err(|_| Unpack::Damaged)?;
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let text = text.trim_start_matches('\u{feff}');
    if commas(text) > MAX_SAMPLES + OTHER_COMMAS {
        return Err(Unpack::TooMuch);
    }
    let read = json::read(text, &options).map_err(|_| Unpack::Damaged)?;
    let wave = wave_of(&read.value).ok_or(Unpack::NotAWave)?;
    if wave.len() > MAX_SAMPLES {
        return Err(Unpack::TooMuch);
    }
    Ok(wave)
}

fn wave_of(v: &Value) -> Option<Wave> {
    let Value::Object(fields) = v else {
        return None;
    };
    let Some(Value::Str(key)) = fields.get("key") else {
        return None;
    };
    if !matches!(fields.get("unit"), Some(Value::Str(u)) if u == "µV") {
        return None;
    }
    let rate = match fields.get("rate") {
        None | Some(Value::Null) => None,
        Some(v) => Some(Number::of(v)?),
    };
    let lead = match fields.get("lead") {
        None => None,
        Some(Value::Null) => Some(None),
        Some(Value::Str(s)) => Some(Some(s.clone())),
        // as the own importer's `sound` has it: an empty or false one is none
        Some(other) if !json::truthy(other) => None,
        Some(_) => return None,
    };
    let Some(Value::Array(items)) = fields.get("samples") else {
        return None;
    };
    let samples: Option<Vec<Number>> = items.iter().map(Number::of).collect();
    Some(Wave::new(key.clone(), rate, lead, samples?))
}

#[cfg(test)]
#[path = "../../tests/unit/ecg.rs"]
mod tests;
