//! What a parse returns, held to what the app can load

use std::borrow::Cow;
use std::collections::HashSet;

use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::text::strip;

mod load;

use super::kinds::is_time;
use super::registry::Problem;
use super::{Budget, Data, Importer, Node, Read, Stop};
use crate::Edition;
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
/// any depth. It is the quick look at a lab spreadsheet's data, which builds its parts itself; [`check_data`] is 0.4.2's
/// `importers.check` whole, in its sentences. Of that this leaves out the shape (the parts and their types, what an event and a lab
/// series need), an event id used twice, details and document links that point at nothing, a key that is no text, and
/// the limit on imports sharing a key: the importers here build those parts themselves. A key twice is a problem even in
/// two imports of one export, where 0.4.2 allows it.
///
/// Of the kinds its fields are held to (`kinds.wrong`) it has the time alone ([`Broken::NotATime`]), whose offset is
/// the file's own; the importers here give every other field a value of its kind, but for the claims importers, which keep a claim's
/// number, status, names and codes as the file has them. An event's time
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

/// Whether the data holds what this importer never brings: a part beside events, details, labs and costs that isn't
/// among its `brings`, or an event of a kind that isn't among its `kinds`. Payments bring no events, labs or costs.
pub fn beyond(importer: &Importer, data: &Data) -> bool {
    let Some(brings) = importer.brings else {
        return false;
    };
    let kinds = importer.kinds;
    // payments bring their own part and nothing of the others
    let alone = brings.contains(&"outOfPocket") && kinds.is_some_and(<[_]>::is_empty);
    let other =
        |kind: Option<&str>| kinds.is_some_and(|kinds| !kind.is_some_and(|k| kinds.contains(&k)));
    for (part, node) in data.node().entries() {
        let required = matches!(part.as_ref(), "events" | "details" | "labs" | "costs");
        if !required && !brings.contains(&part.as_ref()) {
            return true;
        }
        match (part.as_ref(), node) {
            ("events", Node::List(items)) => {
                for event in items {
                    if other(text(&event.into_value(), "k")) {
                        return true;
                    }
                }
            }
            ("events", Node::Value(items)) => {
                if let Value::Array(items) = items.as_ref()
                    && items.iter().any(|event| other(text(event, "k")))
                {
                    return true;
                }
            }
            ("labs" | "costs", Node::List(items)) if alone && items.len() > 0 => return true,
            ("labs" | "costs", Node::Value(items))
                if alone && matches!(items.as_ref(), Value::Array(a) if !a.is_empty()) =>
            {
                return true;
            }
            _ => {}
        }
    }
    false
}

/// 0.4.2's `importers.check` of a tree of values, at most five problems. `files`: the upload's, which a document link has
/// to name. `imports`: the records say which of an export's imports each came from, and two imports' may share a key.
pub fn check_data(
    data: &Value,
    files: Option<&HashSet<&str>>,
    imports: bool,
    edition: Edition,
    b: &mut Budget,
) -> Result<Vec<Problem>, Stop> {
    load::problems(data, files, imports, edition, None, b)
}

/// [`check_data`] of an export of Sanguity's own, `walk` counted for each time its records are gone through
pub(in crate::import) fn check_export(
    data: &Value,
    walk: usize,
    edition: Edition,
    b: &mut Budget,
) -> Result<Vec<Problem>, Stop> {
    load::problems(data, None, true, edition, Some(walk), b)
}
