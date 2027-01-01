//! The records as the rules work on them: events, their details, lab series and what else a profile has. Each keeps its
//! keys in the order they came in, since the page is given them in that order.

use std::borrow::Cow;
use std::collections::BTreeSet;
use std::fmt;

use pycompat::json::{Object, Value};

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

impl Event {
    /// An event from its object; a typed key holding another kind of value stays in `rest` and is counted
    pub fn read(map: Map, _unread: &mut Unread) -> Event {
        Event {
            id: 0,
            import: None,
            kind: "".into(),
            t: None,
            title: None,
            rest: map,
        }
    }

    /// The value at `key` as it would be written, from its typed field where it has one
    pub fn get(&self, _key: &str) -> Option<Cow<'_, Value>> {
        None
    }

    /// The object again, its keys in their order
    pub fn write(self) -> Map {
        Map::new()
    }
}

impl Series {
    pub fn read(map: Map, _unread: &mut Unread) -> Series {
        Series {
            name: "".into(),
            unit: None,
            points: Vec::new(),
            rest: map,
        }
    }

    pub fn write(self) -> Map {
        Map::new()
    }
}

impl Point {
    /// A result from its list; None for one with no time, which can't be shown
    pub fn read(_value: Value, _unread: &mut Unread) -> Option<Point> {
        None
    }

    pub fn write(self) -> Value {
        Value::Null
    }
}

impl Records {
    pub fn read(map: Map, _unread: &mut Unread) -> Records {
        Records {
            rest: map,
            ..Records::default()
        }
    }

    /// Take away the events with these ids, and their details
    pub fn remove_events(&mut self, _ids: &BTreeSet<i64>) {}

    pub fn write(self) -> Map {
        Map::new()
    }
}
