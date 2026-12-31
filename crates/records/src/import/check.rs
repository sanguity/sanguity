//! What a parse returns, held to what the app can load

use std::borrow::Cow;
use std::collections::HashSet;

use pycompat::date::Date;
use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::text::strip;

use super::{Data, Node, Read};
use crate::labs::build::LabData;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Broken {
    /// A name or unit past 4,096 characters, or a text past 1 MiB
    TooLong,
    /// Two events, or two lab series, with one key
    KeyTwice,
    /// A key of nothing but spaces
    EmptyKey,
    /// A number that isn't finite
    NotFinite,
    /// A time of a point that 0.4.2's `kinds.TIME` refuses
    NotATime,
}

/// Characters of a name or a unit, and of any text
const MAX_NAME: usize = 4096;
const MAX_TEXT: usize = 1024 * 1024;

fn longer(s: &str, most: usize) -> bool {
    s.len() > most && s.chars().nth(most).is_some()
}

/// What of `s` follows `shape`, where a `0` in the shape is any digit and every other character is itself
fn after<'a>(s: &'a [u8], shape: &str) -> Option<&'a [u8]> {
    let (head, rest) = s.split_at_checked(shape.len())?;
    let fits = head.iter().zip(shape.bytes()).all(|(&c, want)| match want {
        b'0' => c.is_ascii_digit(),
        _ => c == want,
    });
    fits.then_some(rest)
}

/// The number the two digits at `at` say
fn two(s: &[u8], at: usize) -> u32 {
    let digit = |i: usize| s.get(i).map_or(0, |c| u32::from(c.wrapping_sub(b'0')));
    digit(at) * 10 + digit(at.saturating_add(1))
}

/// Whether 0.4.2's `kinds.TIME` takes a text: a year, a year and month, or a day, with or without a time of day and its
/// offset, and each of them one there is. An offset is under a day either way, its minutes counted whatever they say.
pub(crate) fn is_time(s: &str) -> bool {
    let bytes = s.as_bytes();
    let day = |day: &str| Date::parse(day).is_some();
    // alone, only digits in their places make a day of these
    match bytes.len() {
        4 => return day(&format!("{s}-01-01")),
        7 => return day(&format!("{s}-01")),
        _ => {}
    }
    let Some(rest) = after(bytes, "0000-00-00") else {
        return false;
    };
    if !s.get(..10).is_some_and(day) {
        return false;
    }
    match rest.split_first() {
        None => true,
        Some((b'T' | b' ', clock)) => is_clock(clock),
        Some(_) => false,
    }
}

/// What follows the day and its `T` in [`is_time`]
fn is_clock(s: &[u8]) -> bool {
    let Some(mut rest) = after(s, "00:00") else {
        return false;
    };
    if two(s, 0) > 23 || two(s, 3) > 59 {
        return false;
    }
    if let Some(more) = after(rest, ":00") {
        if two(rest, 1) > 59 {
            return false;
        }
        rest = more;
        if let Some(fraction) = rest.strip_prefix(b".") {
            let digits = fraction.iter().take_while(|c| c.is_ascii_digit()).count();
            if digits == 0 {
                return false;
            }
            rest = fraction.get(digits..).unwrap_or_default();
        }
    }
    match rest {
        [] | [b'Z'] => true,
        [b'+' | b'-', offset @ ..] => {
            let minutes = if after(offset, "00:00") == Some(&[]) {
                two(offset, 3)
            } else if after(offset, "0000") == Some(&[]) {
                two(offset, 2)
            } else {
                return false;
            };
            two(offset, 0) * 60 + minutes < 24 * 60
        }
        _ => false,
    }
}

/// The items of the list at `key`
fn list<'a>(data: &'a Value, key: &str) -> &'a [Value] {
    match data {
        Value::Object(map) => match map.get(key) {
            Some(Value::Array(items)) => items,
            _ => &[],
        },
        _ => &[],
    }
}

fn text<'a>(item: &'a Value, key: &str) -> Option<&'a str> {
    match item {
        Value::Object(map) => match map.get(key) {
            Some(Value::Str(s)) => Some(s),
            _ => None,
        },
        _ => None,
    }
}

/// The rules are in three places, and one added or changed goes to each that can meet it: [`held`] (a tree of values),
/// [`by_part`] (a lab spreadsheet's data, made a part at a time) and [`by_field`] (the same where no walk can find
/// anything, read from the fields; so it has the names, units and keys alone). A rule added to [`held`] alone is passed
/// over for every ordinary spreadsheet. `tests/import_check.rs` breaks each rule in every way.
///
/// Every problem found: names and units, then keys, then the times of points, then every text and number at
/// any depth. Of 0.4.2's `importers.check` it leaves out the shape (the parts and their types, what an event and a lab
/// series need), an event id used twice, details and document links that point at nothing, a key that is no text, and
/// the limit on imports sharing a key: the importers here build those parts themselves. A key twice is a problem even in
/// two imports of one export, where 0.4.2 allows it.
///
/// Of the kinds its fields are held to (`kinds.wrong`) it has the time alone ([`Broken::NotATime`]), whose offset is
/// the file's own; the importers here give every other field a value of its kind. An event's time
/// may be any text, as in 0.4.2.
pub fn check(read: &Read) -> Vec<Broken> {
    let mut found = Found::default();
    match &read.data {
        Data::Value(data) => held(data, &mut found),
        // no walk finds anything in texts this short: two of them joined are under [`MAX_TEXT`]
        Data::Labs(labs) if labs.plain(MAX_TEXT / 4) => by_field(labs, &mut found),
        Data::Labs(labs) => by_part(labs, &mut found),
    }
    let mut out = found.names;
    out.extend(found.keys);
    out.extend(found.times);
    out.extend(found.walked);
    out
}

/// What was found, kept apart so that it is said in one order whatever order the data is gone through in
#[derive(Default)]
struct Found {
    names: Vec<Broken>,
    keys: Vec<Broken>,
    times: Vec<Broken>,
    walked: Vec<Broken>,
}

impl Found {
    /// A name or unit among `fields` of `item`
    fn names(&mut self, item: &Value, fields: &[&str]) {
        let long = |f: &&str| text(item, f).is_some_and(|s| longer(s, MAX_NAME));
        if fields.iter().any(long) {
            self.names.push(Broken::TooLong);
        }
    }

    /// The key of `item`, `seen` having those of its part before it
    fn key<'a>(&mut self, item: &'a Value, seen: &mut HashSet<Cow<'a, str>>) {
        if let Some(key) = text(item, "key") {
            self.one_key(Cow::Borrowed(key), seen);
        }
    }

    fn one_key<'a>(&mut self, key: Cow<'a, str>, seen: &mut HashSet<Cow<'a, str>>) {
        if strip(&key).is_empty() {
            self.keys.push(Broken::EmptyKey);
        } else if !seen.insert(key) {
            self.keys.push(Broken::KeyTwice);
        }
    }

    fn time(&mut self, t: &str) {
        if !is_time(t) {
            self.times.push(Broken::NotATime);
        }
    }

    /// The time of a point, in numbers or in text: its first place, which has to be a time
    fn point_time(&mut self, point: &Value) {
        let Value::Array(places) = point else {
            return;
        };
        match places.first() {
            Some(Value::Str(t)) => self.time(t),
            _ => self.times.push(Broken::NotATime),
        }
    }

    fn long_key(&mut self, key: &str) {
        if longer(key, MAX_TEXT) {
            self.walked.push(Broken::TooLong);
        }
    }

    /// Every text and number of `value`, by a stack, not recursion: a crafted file may nest deeply
    fn walk(&mut self, value: &Value) {
        let mut open = vec![value];
        while let Some(value) = open.pop() {
            match value {
                Value::Str(s) if longer(s, MAX_TEXT) => self.walked.push(Broken::TooLong),
                Value::Float(x) | Value::Decimal(x, _) if !x.is_finite() => {
                    self.walked.push(Broken::NotFinite);
                }
                // a whole number no float can hold
                Value::Int(Int::Big(digits))
                    if !parse_float(digits).is_some_and(f64::is_finite) =>
                {
                    self.walked.push(Broken::NotFinite);
                }
                Value::Array(items) => open.extend(items.iter().rev()),
                Value::Object(map) => {
                    for (key, item) in map.iter().rev() {
                        self.long_key(key);
                        open.push(item);
                    }
                }
                _ => {}
            }
        }
    }
}

fn held(data: &Value, found: &mut Found) {
    for (part, fields) in [("events", &["title"][..]), ("labs", &["name", "unit"])] {
        for item in list(data, part) {
            found.names(item, fields);
        }
    }
    for part in ["events", "labs", "problems", "upcoming"] {
        let mut seen = HashSet::new();
        for item in list(data, part) {
            found.key(item, &mut seen);
        }
    }
    for series in list(data, "labs") {
        for points in ["pts", "txt"] {
            for point in list(series, points) {
                found.point_time(point);
            }
        }
    }
    found.walk(data);
}

/// As [`by_part`] where there is nothing for the walk to find: the names, units and keys, without making the parts
fn by_field(labs: &LabData, found: &mut Found) {
    let mut seen = HashSet::new();
    for (title, key) in labs.event_names() {
        if longer(title, MAX_NAME) {
            found.names.push(Broken::TooLong);
        }
        found.one_key(Cow::Owned(key), &mut seen);
    }
    let mut seen = HashSet::new();
    for (name, key, unit) in labs.series_names() {
        if longer(name, MAX_NAME) || longer(unit, MAX_NAME) {
            found.names.push(Broken::TooLong);
        }
        found.one_key(Cow::Borrowed(key), &mut seen);
    }
}

/// As [`held`], a part at a time: each event, detail and point is made, looked at and let go
fn by_part(labs: &LabData, found: &mut Found) {
    let mut seen = HashSet::new();
    for event in labs.events() {
        found.names(&event, &["title"]);
        if let Some(key) = text(&event, "key") {
            found.one_key(Cow::Owned(key.to_owned()), &mut seen);
        }
        found.walk(&event);
    }
    drop(seen);
    for (_, detail) in labs.details() {
        found.walk(&detail);
    }
    let mut seen = HashSet::new();
    for series in labs.series_nodes() {
        let Node::Map(fields) = series else {
            continue;
        };
        for (field, node) in fields {
            found.long_key(&field);
            match node {
                Node::Value(value) => {
                    let name = matches!(field.as_ref(), "name" | "unit");
                    if let Value::Str(s) = value.as_ref() {
                        if name && longer(s, MAX_NAME) {
                            found.names.push(Broken::TooLong);
                        }
                        if field == "key" {
                            found.one_key(Cow::Owned(s.clone()), &mut seen);
                        }
                    }
                    found.walk(&value);
                }
                // its points
                Node::List(points) => {
                    for point in points {
                        let point = point.into_value();
                        found.point_time(&point);
                        found.walk(&point);
                    }
                }
                Node::Map(_) => {}
            }
        }
    }
}
