//! The records collected from the exports of one upload

use std::collections::{BTreeMap, HashSet};

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Int, Key, Object, Value};

use crate::import::ccda;
use crate::import::limits::{RESULT_BYTES, SERIES_BYTES};
use crate::import::shared::{CANT_BE_ADDED, Left, LeftOut, Names};
use crate::import::{Ask, Budget, Notes, Stop, Warning};
use crate::keys::names::unit_split;
use crate::keys::source::{Field, Unique, epic_visit_id, hash_c};
use crate::labs::names::SeriesUnits;
use crate::labs::row::block;

use super::lists::Lists;

const NAME: &str = "epic-mychart";

pub(super) fn str_value(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// A text, or null for none
pub(super) fn opt(s: Option<&str>) -> Value {
    s.map_or(Value::Null, str_value)
}

pub(super) fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

/// A record of these fields, in this order
pub(super) fn record(fields: Vec<(&'static str, Value)>) -> Object {
    fields.into_iter().map(|(k, v)| (Key::from(k), v)).collect()
}

/// The key of a record without an id of its own: a hash of what tells it apart
pub(super) fn hkey(fields: &[Field]) -> String {
    hash_c(NAME, fields)
}

/// One point of a series
pub(super) struct Point {
    pub t: String,
    /// The number; of a text result, none
    pub x: f64,
    pub fields: Vec<Value>,
}

#[derive(Default)]
pub(super) struct Series {
    pub unit: String,
    /// `unit` as [`unit_split`] compares it
    pub split: String,
    pub points: Vec<Point>,
    /// The time and the value as given of each result that is no number
    pub texts: Vec<(String, Value)>,
    /// The component's id
    pub code: Option<Value>,
    /// Told apart by what it was measured in, so never the blood test's code
    pub apart: bool,
    /// Vital signs, of which one of each minute is kept
    pub vital: bool,
    pub loinc: Option<String>,
    /// The orders its results were of, each with how often
    pub panels: IndexMap<String, usize>,
}

/// One event to add
pub(super) struct Record<'a> {
    pub t: &'a str,
    pub kind: &'a str,
    pub title: &'a str,
    /// A text, or null
    pub sub: Value,
    pub detail: Option<Object>,
    pub end: Option<&'a str>,
    pub key: String,
    /// What else it says; a field with nothing in it is left out
    pub extra: Vec<(&'static str, Value)>,
}

pub(super) struct Out<'a> {
    pub ask: &'a Ask,
    /// The listed "(External)" names, each with its lab's
    pub external: IndexMap<&'a str, &'a str>,
    pub events: Vec<Object>,
    /// By the event's id
    pub details: BTreeMap<usize, Object>,
    pub labs: IndexMap<String, Series>,
    /// What unit each series of `labs` is in
    pub units: SeriesUnits,
    /// By the minute: the time, the pounds and the source
    pub weights: BTreeMap<String, (String, f64, String)>,
    pub warnings: Vec<Warning>,
    pub left: LeftOut,
    pub problems: Vec<Object>,
    pub family: Vec<Object>,
    /// The visit records' visits and stays, as the C-CDA reader gives them
    pub visits: ccda::Out,
    pub lists: Lists,
    /// The titles of the visit records' sections that aren't read, each with how many entries they had
    pub unread: IndexMap<String, usize>,
    /// Weights in a unit not known: the unit, when and the value
    pub odd_units: HashSet<[String; 3]>,
    /// Numbers no browser reads, left out
    pub not_finite: u32,
    pub notes: Notes,
    pub took: IndexSet<String>,
    keys: Unique,
    last_id: usize,
    /// The day and title of each stay with a discharge date
    stays: HashSet<(String, String)>,
}

impl<'a> Out<'a> {
    pub(super) fn new(ask: &'a Ask) -> Out<'a> {
        let mut visits = ccda::Out::default();
        visits.raw_keys = true;
        Out {
            ask,
            external: ask.names.external_aliases(),
            events: Vec::new(),
            details: BTreeMap::new(),
            labs: IndexMap::new(),
            units: SeriesUnits::default(),
            weights: BTreeMap::new(),
            warnings: Vec::new(),
            left: LeftOut::default(),
            problems: Vec::new(),
            family: Vec::new(),
            visits,
            lists: Lists::default(),
            unread: IndexMap::new(),
            odd_units: HashSet::new(),
            not_finite: 0,
            notes: Notes::default(),
            took: IndexSet::new(),
            keys: Unique::default(),
            last_id: 0,
            stays: HashSet::new(),
        }
    }

    /// `key`, or where another record has it a hash of `fields`; a number after it for the same content again
    pub(super) fn unique(
        &mut self,
        key: String,
        fields: &[Field],
        b: &mut Budget,
    ) -> Result<String, Stop> {
        let hash = self.keys.has(&key).then(|| hkey(fields));
        let key = self.keys.take(key, hash.as_deref()).key;
        b.hold(block(key.len()) + 2 * size_of::<String>())?;
        Ok(key)
    }

    /// Adds an event and gives its id; none without a time, and none for a stay already there
    pub(super) fn add(&mut self, r: Record, b: &mut Budget) -> Result<Option<usize>, Stop> {
        if r.t.is_empty() {
            return Ok(None);
        }
        let discharged = r.detail.as_ref().and_then(|d| d.get("discharge"));
        if r.kind == "stay" && discharged.is_some_and(crate::labs::names::truthy) {
            let day = (
                pycompat::text::first(r.t, 10).to_owned(),
                r.title.to_owned(),
            );
            if self.stays.contains(&day) {
                return Ok(None);
            }
            b.hold(block(day.0.len()) + block(day.1.len()) + 2 * size_of::<(String, String)>())?;
            self.stays.insert(day);
        }
        self.last_id += 1;
        let id = self.last_id;
        let mut event = vec![
            ("id", int(id)),
            ("t", str_value(r.t)),
            ("k", str_value(r.kind)),
            ("title", str_value(r.title)),
            ("sub", r.sub),
        ];
        if !r.key.is_empty() {
            let sub = match event.last() {
                Some((_, Value::Str(s))) => Field::Text(s),
                _ => Field::Null,
            };
            let fields = [
                Field::Text(r.t),
                Field::Text(r.kind),
                Field::Text(r.title),
                sub,
            ];
            let key = match r.kind {
                "visit" | "stay" if r.key.starts_with("ccda:") => epic_visit_id(r.kind, &r.key),
                _ => r.key,
            };
            let key = self.unique(key, &fields, b)?;
            event.push(("key", Value::Str(key)));
        }
        if let Some(end) = r.end.filter(|end| !end.is_empty()) {
            event.push(("end", str_value(end)));
        }
        event.extend(r.extra.into_iter().filter(|(_, value)| match value {
            Value::Null => false,
            Value::Str(s) => !s.is_empty(),
            Value::Array(items) => !items.is_empty(),
            _ => true,
        }));
        let event = Value::Object(record(event));
        b.hold(ccda::heap(&event) + RESULT_BYTES)?;
        if let Value::Object(event) = event {
            self.events.push(event);
        }
        if let Some(detail) = r.detail.filter(|d| !d.is_empty()) {
            let detail = Value::Object(detail);
            b.hold(ccda::heap(&detail))?;
            if let Value::Object(detail) = detail {
                self.details.insert(id, detail);
            }
        }
        Ok(Some(id))
    }

    /// The series `name`, new where there is none, in `unit`
    pub(super) fn series(
        &mut self,
        name: &str,
        unit: &str,
        b: &mut Budget,
    ) -> Result<&mut Series, Stop> {
        if !self.labs.contains_key(name) {
            b.hold(SERIES_BYTES + 4 * block(name.len()) + 4 * block(unit.len()))?;
            self.units.add(name, unit);
        }
        Ok(self.labs.entry(name.to_owned()).or_insert_with(|| Series {
            unit: unit.to_owned(),
            split: unit_split(unit),
            ..Series::default()
        }))
    }

    /// A note of something left out
    pub(super) fn leave(&mut self, left: Left, b: &mut Budget) -> Result<(), Stop> {
        self.left.add(self.ask.edition, &mut self.warnings, left, b)
    }

    /// A file of the export that can't be read
    pub(super) fn unread_file(
        &mut self,
        said: String,
        rel: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        self.leave(
            Left {
                said: Some(said),
                n: 1,
                one: "file can't be read",
                many: "files can't be read",
                so: CANT_BE_ADDED,
                names: Names::Files(&[rel]),
            },
            b,
        )
    }
}
