//! Records a person types in by hand (0.4.2's `manual_items.py` and the reading in `routes_manual.py`): lab results,
//! and every other kind Sanguity imports, each field checked and said, and those that read as the records the app
//! loads. Every value arrives as text, as typed. Nothing here opens a database or reads the clock.
//!
//! A save is read in the order of 0.4.2's `routes_manual.checked`, which the results depend on. A step marked
//! "caller" needs what a profile holds or what the request is, and has no function here.
//!
//! 1. [`check_limits`] on the lists as sent. Caller: a lone surrogate or a unit choice's reference over 20
//!    characters ends the request.
//! 2. [`read_rows`], with the lab names **without** `as_reported`.
//! 3. Caller: the names the profile keeps as typed; the names `as_reported(kept)` give are the ones of steps 4 to 6
//!    and 13.
//! 4. Caller: each good row's match to a series of the profile.
//! 5. [`lab_rows`]. Caller: the remembered matches, applied to a copy.
//! 6. [`LabData::series_of`](crate::labs::build::LabData::series_of) on step 5's data, before that copy's changes:
//!    the series of each good row. Caller: the rows' own series, charted names and codes.
//! 7. Caller: the unit questions.
//! 8. [`read_items`].
//! 9. [`event_base`] of the lab data.
//! 10. Caller: a [`Record::height`] dated before the birth date is [refused](Record::refuse), and what About this
//!     person already has of one is noted.
//! 11. [`build`] of the records that are [ok](Record::ok), then the caller's vital signs charted under other names,
//!     then [`combine`].
//! 12. [`watch_duplicates`], [`own_payment_keys`] and [`watch_replaces`] (its notes go onto the records), with the
//!     caller's other duplicates.
//! 13. [`Row::describe`] for each row.
//! 14. [`problems`], after every refusal.

mod build;
mod events;
mod fields;
mod have;
mod kind;
mod measures;
mod money;
mod rows;
mod whole;

use std::fmt;

use pycompat::json::{Int, Object, Value};

pub use build::{Built, Origin, Seen, build};
pub use fields::read_items;
pub use have::{own_payment_keys, watch_duplicates, watch_replaces};
pub use kind::{KINDS, KindOf};
pub use rows::{Row, read_rows};
pub use whole::{TooMany, check_limits, combine, event_base, lab_rows, problems};

/// The source of what was typed, shown beside it
pub const SOURCE: &str = "Typed in";
/// The most lab rows one save holds
pub const MAX_ROWS: usize = 200;
/// The most records of the other kinds one save holds
pub const MAX_ITEMS: usize = 100;

/// A finished upload's file that a typed record names
#[derive(Clone, PartialEq, Eq)]
pub struct Stored {
    /// Where the upload keeps it
    pub file: String,
    /// Its kind by its bytes
    pub ext: String,
}

impl fmt::Debug for Stored {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Stored")
    }
}

/// The file a record names by its upload and its name there. The inner error is why it can't be used, in words, and
/// is the record's problem; the outer one ends the reading and [`read_items`] gives it back. Whoever answers:
///
/// - answers only for a file that the upload named holds, for whoever is saving;
/// - answers the same upload and name again from memory, without looking a second time.
pub type Uploads<'a, E> = dyn FnMut(i64, &str) -> Result<Result<Stored, String>, E> + 'a;

/// An event a record adds, with its detail and its Costs row where it has them
#[derive(Clone, PartialEq)]
pub(crate) struct Event {
    pub(crate) event: Object,
    pub(crate) detail: Option<Object>,
    pub(crate) cost: Option<Object>,
}

/// A point of a clinic's vital sign, in the series named
#[derive(Clone, PartialEq)]
pub(crate) struct Point {
    pub(crate) name: &'static str,
    pub(crate) unit: &'static str,
    pub(crate) loinc: &'static str,
    pub(crate) point: Value,
}

/// What one record adds
#[derive(Clone, Default, PartialEq)]
pub struct Parts {
    pub(crate) events: Vec<Event>,
    pub(crate) points: Vec<Point>,
    pub(crate) problems: Vec<Value>,
    pub(crate) upcoming: Vec<Value>,
    pub(crate) payments: Vec<Value>,
    pub(crate) weights: Vec<Value>,
    /// Daily values of the watch summary: the metric, the day and the number
    pub(crate) daily: Vec<(&'static str, String, Value)>,
    pub(crate) workouts: Vec<Value>,
    /// Readings taken at home: the watch summary's list and the row
    pub(crate) readings: Vec<(&'static str, Vec<Value>)>,
    pub(crate) heights: Vec<Value>,
    /// The address a detail opens a file by, and where the file is stored
    pub(crate) files: Vec<(String, String)>,
}

impl fmt::Debug for Parts {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Parts")
    }
}

/// One typed record, read
#[derive(Clone, PartialEq)]
pub struct Record {
    /// Its place among those sent, from 1
    pub n: usize,
    /// The kind as sent
    pub kind: String,
    /// The kind, where it is one Sanguity knows
    pub of: Option<KindOf>,
    /// Each problem once
    pub problems: Vec<String>,
    /// Each field with a problem, and its first
    pub fields: Vec<(&'static str, String)>,
    pub notes: Vec<String>,
    /// What it adds; none where it has a problem
    pub parts: Option<Parts>,
    /// What makes it the same as another typed in the same save
    pub ident: Option<Value>,
    /// One line of what it became, split at its own dates: the dates are at the odd places, as stored
    pub summary_parts: Option<Vec<String>>,
}

/// The number and kind alone
impl fmt::Debug for Record {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Record")
            .field("n", &self.n)
            .field("of", &self.of)
            .finish_non_exhaustive()
    }
}

impl Record {
    pub fn ok(&self) -> bool {
        self.problems.is_empty()
    }

    /// The entry a height record adds to About this person's history, where it reads
    pub fn height(&self) -> Option<&Value> {
        self.parts.as_ref()?.heights.first()
    }

    /// The files the record opens: the address a detail has, and where the file is stored
    pub fn files(&self) -> &[(String, String)] {
        self.parts.as_ref().map_or(&[], |parts| &parts.files)
    }

    /// Refuses the record for `why`, said of `field`: it adds nothing
    pub fn refuse(&mut self, field: &'static str, why: impl Into<String>) {
        let why = why.into();
        if !self.fields.iter().any(|(held, _)| *held == field) {
            self.fields.push((field, why.clone()));
        }
        if !self.problems.contains(&why) {
            self.problems.push(why);
        }
        self.parts = None;
    }

    /// The record as 0.4.2 holds it, what it adds left out
    pub fn to_value(&self) -> Value {
        let mut out = Object::new();
        out.insert("n", count(self.n));
        out.insert("kind", text(&self.kind));
        if let Some(kind) = self.of {
            out.insert("label", text(kind.label()));
        }
        out.insert("ok", Value::Bool(self.ok()));
        out.insert("problems", texts(&self.problems));
        let fields = self.fields.iter().map(|(f, why)| (*f, text(why)));
        out.insert("fields", Value::Object(fields.collect()));
        out.insert("notes", texts(&self.notes));
        if self.of.is_some() {
            out.insert("ident", self.ident.clone().unwrap_or(Value::Null));
        }
        if let Some(parts) = &self.summary_parts {
            out.insert("summary_parts", texts(parts));
            out.insert("summary", text(parts.concat()));
        }
        Value::Object(out)
    }
}

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn texts(all: &[String]) -> Value {
    Value::Array(all.iter().map(text).collect())
}

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}
