//! The records of an upload that the profile has already, as the review's other parts hold them

use crate::snapshot::records::Map;
use indexmap::IndexMap;
use pycompat::json::Value;
use std::collections::BTreeMap;
use std::collections::BTreeSet;
use std::fmt;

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
        Ok(())
    }
}

impl Dups {
    /// As 0.4.2 holds them, sets as sorted lists
    pub fn value(&self) -> Value {
        Value::Null
    }
}
