//! The records of an upload that the profile has already, as the review's other parts hold them

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Int, Value};

use crate::snapshot::records::Map;

/// Indexes of results or entries, by their series or list
pub type Places = BTreeMap<usize, BTreeSet<usize>>;

/// A result here that an upload's result updates in place
#[derive(Clone, PartialEq)]
pub struct Update {
    pub result: i64,
    /// The event of its row here, and the row's index in it
    pub event: i64,
    pub row: usize,
    /// Its row in the upload, by the event's id there
    pub at: Option<(String, usize)>,
}

/// What a record here becomes when its source sends it again saying something else
#[derive(Clone, PartialEq)]
pub struct Rewrite {
    pub id: i64,
    pub body: Map,
    pub detail: Value,
    pub cost: Value,
    /// `[field, before, after]` of each field that differs
    pub what: Vec<Value>,
}

/// An entry of a profile-wide list as it would be
#[derive(Clone, PartialEq)]
pub struct Entry {
    /// The import whose entry it is
    pub import: i64,
    pub key: String,
    pub entry: Value,
    pub what: Vec<Value>,
}

/// The records here that are updated in place
#[derive(Clone, Default, PartialEq)]
pub struct Changed {
    pub events: BTreeSet<String>,
    pub meta: IndexMap<String, BTreeSet<usize>>,
    pub rows: IndexMap<String, Vec<Rewrite>>,
    pub entries: IndexMap<(String, usize), Entry>,
}

/// The records of an upload that the profile has already. An event is named by its id as a text, a result by its
/// series' index and its own.
#[derive(Clone, Default, PartialEq)]
pub struct Dups {
    pub events: BTreeSet<String>,
    pub points: Places,
    pub txt: Places,
    /// Series with nothing in them that are here already
    pub series: BTreeSet<usize>,
    pub meta: IndexMap<String, BTreeSet<usize>>,
    /// Results here already that are saved with what they say of their range and flag
    pub copies: Places,
    pub brings: BTreeMap<usize, BTreeMap<usize, &'static str>>,
    /// The results new although one alike is here, each with its row: by series, whether a text result, and index
    pub placed: BTreeMap<(usize, u8, usize), Option<(String, usize)>>,
    /// The upload's rows that are records here
    pub known: IndexMap<String, BTreeSet<usize>>,
    pub updates: BTreeMap<usize, BTreeMap<usize, Vec<Update>>>,
    pub older: BTreeMap<usize, BTreeMap<usize, Vec<Update>>>,
    /// What the result here says, of those updated or older, and whether neither is known to be the newer
    pub was: BTreeMap<usize, BTreeMap<usize, (Value, bool)>>,
    /// The row of each copy
    pub at: BTreeMap<usize, BTreeMap<usize, (String, usize)>>,
    /// The rows a result event is kept with, where not all
    pub rows: IndexMap<String, BTreeSet<usize>>,
    pub changed: Changed,
}

/// The type's name only: it holds what records say
impl fmt::Debug for Dups {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Dups")
    }
}

fn list_value(items: impl IntoIterator<Item = Value>) -> Value {
    Value::Array(items.into_iter().collect())
}

pub(super) fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn object(entries: impl IntoIterator<Item = (String, Value)>) -> Value {
    Value::Object(entries.into_iter().collect())
}

fn set(of: &BTreeSet<usize>) -> Value {
    list_value(of.iter().map(|&n| int(n)))
}

fn by_series<T>(of: &BTreeMap<usize, T>, one: impl Fn(&T) -> Value) -> Value {
    object(of.iter().map(|(i, v)| (i.to_string(), one(v))))
}

fn place(at: &(String, usize)) -> Value {
    list_value([Value::Str(at.0.clone()), int(at.1)])
}

fn updated(of: &BTreeMap<usize, BTreeMap<usize, Vec<Update>>>) -> Value {
    let one = |u: &Update| {
        object([
            ("result".to_owned(), Value::Int(Int::Small(u.result))),
            ("event".to_owned(), Value::Int(Int::Small(u.event))),
            ("row".to_owned(), int(u.row)),
            ("at".to_owned(), u.at.as_ref().map_or(Value::Null, place)),
        ])
    };
    by_series(of, |results| {
        by_series(results, |us| list_value(us.iter().map(one)))
    })
}

impl Changed {
    fn value(&self) -> Value {
        let rewrite = |r: &Rewrite| {
            list_value([
                Value::Int(Int::Small(r.id)),
                Value::Object(r.body.clone()),
                r.detail.clone(),
                r.cost.clone(),
                list_value(r.what.iter().cloned()),
            ])
        };
        let entry = |e: &Entry| {
            list_value([
                Value::Int(Int::Small(e.import)),
                Value::Str(e.key.clone()),
                e.entry.clone(),
                list_value(e.what.iter().cloned()),
            ])
        };
        let events = self.events.iter().map(|e| Value::Str(e.clone()));
        let meta = self.meta.iter().map(|(k, v)| (k.clone(), set(v)));
        let rows = self.rows.iter();
        let rows = rows.map(|(k, v)| (k.clone(), list_value(v.iter().map(rewrite))));
        let entries = self.entries.iter();
        let entries = entries.map(|((path, n), e)| (format!("{path}|{n}"), entry(e)));
        object([
            ("events".to_owned(), list_value(events)),
            ("meta".to_owned(), object(meta)),
            ("rows".to_owned(), object(rows)),
            ("entries".to_owned(), object(entries)),
        ])
    }
}

impl Dups {
    /// As 0.4.2 holds them, sets as sorted lists
    pub fn value(&self) -> Value {
        let texts = |of: &BTreeSet<String>| list_value(of.iter().map(|t| Value::Str(t.clone())));
        let placed = self.placed.iter().map(|((i, text, n), row)| {
            let row = row.as_ref().map_or(Value::Null, place);
            (format!("{i}|{text}|{n}"), row)
        });
        let brings = by_series(&self.brings, |of| {
            by_series(of, |what| Value::Str((*what).to_owned()))
        });
        let was = by_series(&self.was, |of| {
            by_series(of, |(q, unsure)| {
                list_value([q.clone(), Value::Bool(*unsure)])
            })
        });
        let meta = self.meta.iter().map(|(k, v)| (k.clone(), set(v)));
        let rows = self.rows.iter().map(|(k, v)| (k.clone(), set(v)));
        let known = self.known.iter().map(|(k, v)| (k.clone(), set(v)));
        object([
            ("events".to_owned(), texts(&self.events)),
            ("points".to_owned(), by_series(&self.points, set)),
            ("txt".to_owned(), by_series(&self.txt, set)),
            ("series".to_owned(), set(&self.series)),
            ("meta".to_owned(), object(meta)),
            ("copies".to_owned(), by_series(&self.copies, set)),
            ("brings".to_owned(), brings),
            ("placed".to_owned(), object(placed)),
            ("known".to_owned(), object(known)),
            ("updates".to_owned(), updated(&self.updates)),
            ("was".to_owned(), was),
            ("older".to_owned(), updated(&self.older)),
            (
                "at".to_owned(),
                by_series(&self.at, |of| by_series(of, place)),
            ),
            ("rows".to_owned(), object(rows)),
            ("changed".to_owned(), self.changed.value()),
        ])
    }

    /// What the possible matches leave out: the series here already, and of each of the others the results not saved
    /// as new ones
    pub(super) fn matching(&self) -> (BTreeSet<usize>, Places) {
        let mut out = self.points.clone();
        for (&i, ns) in &self.copies {
            out.entry(i).or_default().extend(ns);
        }
        for (&i, us) in &self.updates {
            out.entry(i).or_default().extend(us.keys());
        }
        (self.series.clone(), out)
    }
}
