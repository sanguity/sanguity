//! The records as the rules work on them: events, their details, lab series and what else a profile has. Each keeps its
//! keys in the order they came in, since the page is given them in that order.

use std::borrow::Cow;
use std::collections::BTreeSet;
use std::fmt;

use pycompat::json::{Int, Object, Value};
use pycompat::number::parse_float;

use super::unread::Unread;

/// A JSON object, its keys in Python's order
pub type Map = Object;

/// The records as imported, before corrections and what is worked out
pub type Imported = Records;

/// The records while they are being put together
pub type Working = Records;

/// An event. Each typed field's key stays in `rest`, holding null, to mark its place.
#[derive(Clone)]
pub struct Event {
    pub id: i64,
    /// The import it came with ("imp")
    pub import: Option<i64>,
    /// "k"
    pub kind: Box<str>,
    pub t: Option<Box<str>>,
    pub title: Option<Box<str>>,
    pub rest: Map,
}

/// A lab series, with its results ("pts"). Each typed field's key stays in `rest`, holding null, to mark its place.
#[derive(Clone)]
pub struct Series {
    pub name: Box<str>,
    pub unit: Option<Box<str>>,
    pub points: Vec<Point>,
    pub rest: Map,
}

/// A result, stored as a list: time, number, low, high, flag, value as reported, source, and more where there is more
#[derive(Clone)]
pub struct Point {
    pub t: Box<str>,
    /// The number, which `rest` keeps too, whole or not as it was written. Every result read has one: none is where a
    /// rule takes it away, and `rest[1]` is then written as null.
    pub value: Option<f64>,
    /// The event it is drawn under, where a rule finds one: a stored result names none
    pub event: Option<i64>,
    /// The whole list, the time's place holding null
    pub rest: Vec<Value>,
}

/// A profile's records
#[derive(Clone, Default)]
pub struct Records {
    pub events: Vec<Event>,
    /// Each event's details, by its id as a text. Taking one entry out costs the map's length: `remove_events` takes
    /// many in one pass.
    pub details: Map,
    pub labs: Vec<Series>,
    pub costs: Vec<Value>,
    /// Everything else, with null at the places of the four above
    pub rest: Map,
    /// The records a bill or a payment's receipt points at, kept where the costs couldn't be made and so don't say;
    /// no part of what is written
    pub billed: BTreeSet<i64>,
}

macro_rules! named_only {
    ($($name:ident)*) => {$(
        /// The type's name only: it holds what a record says
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

named_only!(Event Series Point Records);

// A typed field is taken out of `rest` only where it holds that kind of value, leaving its place marked: by null for a
// text or a number, by an empty list or object for those. Another kind stays where it is, and is counted.

/// The text at `key`, null left in its place; an empty one stays where `empty` says a field can't tell it from none
fn take_text(map: &mut Map, key: &str, empty: bool, mut odd: impl FnMut()) -> Option<Box<str>> {
    let held = map.get_mut(key)?;
    match held {
        Value::Str(text) if empty || !text.is_empty() => {
            let text = std::mem::take(text).into_boxed_str();
            *held = Value::Null;
            Some(text)
        }
        Value::Str(_) | Value::Null => None,
        _ => {
            odd();
            None
        }
    }
}

/// The whole number at `key`; 0 stays where it is, as a field that holds none reads
fn take_int(map: &mut Map, key: &str, mut odd: impl FnMut()) -> Option<i64> {
    let held = map.get_mut(key)?;
    match held {
        Value::Int(Int::Small(n)) => {
            let n = *n;
            if n != 0 {
                *held = Value::Null;
            }
            Some(n)
        }
        Value::Null => None,
        _ => {
            odd();
            None
        }
    }
}

/// The items of the list at `key`, an empty one left in its place
fn take_list(map: &mut Map, key: &str, mut odd: impl FnMut()) -> Vec<Value> {
    match map.get_mut(key) {
        Some(Value::Array(items)) => std::mem::take(items),
        Some(Value::Null) | None => Vec::new(),
        Some(_) => {
            odd();
            Vec::new()
        }
    }
}

/// `items` at `key`, where a list was taken from there or there is something to put
fn put_list(map: &mut Map, key: &'static str, items: Vec<Value>) {
    if matches!(map.get(key), Some(Value::Array(_))) || !items.is_empty() {
        map.insert(key, Value::Array(items));
    }
}

fn put_text(map: &mut Map, key: &'static str, text: Option<Box<str>>) {
    if let Some(text) = text {
        map.insert(key, Value::Str(text.into()));
    }
}

fn put_int(map: &mut Map, key: &'static str, n: Option<i64>) {
    // a 0 that was read stayed where it was
    if let Some(n) = n.filter(|&n| n != 0) {
        map.insert(key, Value::Int(Int::Small(n)));
    }
}

/// Each object of the list, read by `read`; anything else in it is left out and counted
fn each_object<T>(
    items: Vec<Value>,
    unread: &mut Unread,
    key: &'static str,
    read: impl Fn(Map, &mut Unread) -> T,
) -> Vec<T> {
    let mut out = Vec::with_capacity(items.len());
    for item in items {
        match item {
            Value::Object(map) => out.push(read(map, unread)),
            _ => unread.add("records", key),
        }
    }
    out
}

impl Event {
    /// An event from its object; a typed key holding another kind of value stays in `rest` and is counted
    pub fn read(mut map: Map, unread: &mut Unread) -> Event {
        let id = take_int(&mut map, "id", || unread.add("events", "id"));
        let import = take_int(&mut map, "imp", || unread.add("events", "imp"));
        let kind = take_text(&mut map, "k", false, || unread.add("events", "k"));
        let t = take_text(&mut map, "t", true, || unread.add("events", "t"));
        let title = take_text(&mut map, "title", true, || unread.add("events", "title"));
        Event {
            id: id.unwrap_or_default(),
            import,
            kind: kind.unwrap_or_default(),
            t,
            title,
            rest: map,
        }
    }

    /// The value at `key` as it would be written, from its typed field where it has one
    pub fn get(&self, key: &str) -> Option<Cow<'_, Value>> {
        let int = |n: i64| Value::Int(Int::Small(n));
        let text = |t: &str| Value::Str(t.to_owned());
        // a field that holds nothing leaves the object's own value: a 0, an empty text, or the null of its place
        let typed = match key {
            "id" => Some(self.id).filter(|&n| n != 0).map(int),
            "imp" => self.import.filter(|&n| n != 0).map(int),
            "k" => Some(&*self.kind).filter(|k| !k.is_empty()).map(text),
            "t" => self.t.as_deref().map(text),
            "title" => self.title.as_deref().map(text),
            _ => None,
        };
        typed
            .map(Cow::Owned)
            .or_else(|| self.rest.get(key).map(Cow::Borrowed))
    }

    /// The object again, its keys in their order
    pub fn write(self) -> Map {
        let mut map = self.rest;
        put_int(&mut map, "id", Some(self.id));
        put_int(&mut map, "imp", self.import);
        put_text(&mut map, "k", Some(self.kind).filter(|k| !k.is_empty()));
        put_text(&mut map, "t", self.t);
        put_text(&mut map, "title", self.title);
        map
    }
}

impl Series {
    pub fn read(mut map: Map, unread: &mut Unread) -> Series {
        let name = take_text(&mut map, "name", false, || unread.add("series", "name"));
        let unit = take_text(&mut map, "unit", true, || unread.add("series", "unit"));
        let points = take_list(&mut map, "pts", || unread.add("series", "pts"));
        Series {
            name: name.unwrap_or_default(),
            unit,
            points: points
                .into_iter()
                .filter_map(|point| Point::read(point, unread))
                .collect(),
            rest: map,
        }
    }

    pub fn write(self) -> Map {
        let mut map = self.rest;
        put_text(&mut map, "name", Some(self.name).filter(|n| !n.is_empty()));
        put_text(&mut map, "unit", self.unit);
        put_list(
            &mut map,
            "pts",
            self.points.into_iter().map(Point::write).collect(),
        );
        map
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

impl Point {
    /// A result from its list; None for one with no time or no number, which can't be shown
    pub fn read(value: Value, unread: &mut Unread) -> Option<Point> {
        let mut rest = match value {
            Value::Array(items) => items,
            Value::Null => return None,
            _ => {
                unread.add("results", "body");
                return None;
            }
        };
        // as kinds.py's NUMBER takes one: a number, infinite or not, or a finite one written as text; no true or false
        let value = match rest.get_mut(1) {
            Some(held) => {
                if let Value::Str(text) = held
                    && let Some(x) = parse_float(text).filter(|x| x.is_finite())
                {
                    *held = Value::Float(x);
                }
                matches!(held, Value::Int(_) | Value::Float(_) | Value::Decimal(..))
                    .then(|| number(held))
            }
            None => None,
        };
        let Some(value) = value else {
            unread.add("results", "body");
            return None;
        };
        let Some(Value::Str(t)) = rest.first_mut() else {
            unread.add("results", "body");
            return None;
        };
        let t = std::mem::take(t).into_boxed_str();
        if let Some(first) = rest.first_mut() {
            *first = Value::Null;
        }
        Some(Point {
            t,
            value,
            event: None,
            rest,
        })
    }

    pub fn write(self) -> Value {
        let mut rest = self.rest;
        if let Some(first) = rest.first_mut() {
            *first = Value::Str(self.t.into());
        }
        if let Some(held) = rest.get_mut(1) {
            match (number(held), self.value) {
                // as it was written, whole or not
                (Some(was), Some(is)) if was.to_bits() == is.to_bits() => {}
                (_, Some(is)) => *held = Value::Float(is),
                (Some(_), None) => *held = Value::Null,
                (None, None) => {}
            }
        }
        Value::Array(rest)
    }
}

impl Records {
    pub fn read(mut map: Map, unread: &mut Unread) -> Records {
        let events = take_list(&mut map, "events", || unread.add("records", "events"));
        let labs = take_list(&mut map, "labs", || unread.add("records", "labs"));
        let costs = take_list(&mut map, "costs", || unread.add("records", "costs"));
        let details = match map.get_mut("details") {
            Some(Value::Object(details)) => std::mem::take(details),
            Some(Value::Null) | None => Map::new(),
            Some(_) => {
                unread.add("records", "details");
                Map::new()
            }
        };
        Records {
            events: each_object(events, unread, "events", Event::read),
            details,
            labs: each_object(labs, unread, "labs", Series::read),
            costs,
            rest: map,
            billed: BTreeSet::new(),
        }
    }

    /// Whether "tooMuch" names this part: it couldn't be made, so its absence says nothing of the profile
    pub fn says_left_out(&self, part: &str) -> bool {
        let Some(Value::Array(said)) = self.rest.get("tooMuch") else {
            return false;
        };
        said.iter().any(|v| matches!(v, Value::Str(v) if v == part))
    }

    /// Take away the events with these ids, and their details
    pub fn remove_events(&mut self, ids: &BTreeSet<i64>) {
        self.events.retain(|event| !ids.contains(&event.id));
        let gone: BTreeSet<String> = ids.iter().map(i64::to_string).collect();
        self.details = std::mem::take(&mut self.details)
            .into_iter()
            .filter(|(id, _)| !gone.contains(id.as_str()))
            .collect();
    }

    pub fn write(self) -> Map {
        let mut map = self.rest;
        let events = self.events.into_iter().map(|e| Value::Object(e.write()));
        put_list(&mut map, "events", events.collect());
        if matches!(map.get("details"), Some(Value::Object(_))) || !self.details.is_empty() {
            map.insert("details", Value::Object(self.details));
        }
        let labs = self.labs.into_iter().map(|s| Value::Object(s.write()));
        put_list(&mut map, "labs", labs.collect());
        put_list(&mut map, "costs", self.costs);
        map
    }
}
