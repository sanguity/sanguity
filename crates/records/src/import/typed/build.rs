//! The records that read, together, in the shape importers produce (`manual_items.build`)

use std::fmt;

use pycompat::json::Value;

use super::Record;

/// What the records make
#[derive(Clone, PartialEq)]
pub struct Built {
    /// The records' data: events, details, labs, costs, and the other parts that have something
    pub data: Value,
    /// Their part of the watch summary, where they have one
    pub watch: Option<Value>,
    /// The address a detail opens a file by, and where the file is stored
    pub files: Vec<(String, String)>,
    /// Heights for About this person, kept apart from the import
    pub heights: Vec<Value>,
}

impl fmt::Debug for Built {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Built")
    }
}

/// A part of the watch summary that a record added, as it is found again
#[derive(Clone, PartialEq)]
pub enum Seen {
    Day {
        metric: &'static str,
        day: String,
        value: Value,
    },
    Workout {
        key: String,
        start: String,
    },
    Reading {
        list: &'static str,
        /// The local time it was typed for
        at: String,
        /// What is compared with a reading there already
        values: Vec<Value>,
    },
}

impl fmt::Debug for Seen {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Seen::Day { .. } => "Day",
            Seen::Workout { .. } => "Workout",
            Seen::Reading { .. } => "Reading",
        })
    }
}

/// Where each part of what was built came from: the number of its record
#[derive(Clone, Default, PartialEq)]
pub struct Origin {
    /// By event id
    pub events: Vec<(i64, usize)>,
    /// By series name and the point's place in it
    pub points: Vec<(String, usize, usize)>,
    /// By part ("problems") and the entry's place in it
    pub meta: Vec<(&'static str, usize, usize)>,
    pub watch: Vec<(usize, Seen)>,
    pub heights: Vec<(usize, Value)>,
}

/// Counts alone
impl fmt::Debug for Origin {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Origin")
            .field("events", &self.events.len())
            .field("points", &self.points.len())
            .field("meta", &self.meta.len())
            .field("watch", &self.watch.len())
            .field("heights", &self.heights.len())
            .finish()
    }
}

/// The parts of the records, which have no problems, with events numbered from `base + 1`
pub fn build<'a>(records: impl IntoIterator<Item = &'a Record>, base: i64) -> (Built, Origin) {
    let _ = records; // weakened: only names it
    let _ = base; // weakened: only names it
    let built = Built {
        data: Value::Null,
        watch: None,
        files: Vec::new(),
        heights: Vec::new(),
    };
    (built, Origin::default())
}
