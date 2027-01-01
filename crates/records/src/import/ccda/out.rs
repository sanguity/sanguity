//! The records collected from the documents of one upload

use std::collections::{BTreeMap, HashMap, HashSet};
use std::hash::Hash;

use indexmap::IndexMap;
use pycompat::json::{Int, Key, Object, Value};

use crate::import::limits::{RESULT_BYTES, SERIES_BYTES};
use crate::import::{Budget, Notes, Stop, Warning};
use crate::keys::source::{Field, Unique};
use crate::labs::names::LabNames;
use crate::labs::number::{Number, whole};
use crate::labs::row::block;
use pycompat::text::{first as start, join_words, lower};

use super::doc::{hash_key, when};
use crate::read::xml::Element;

/// A result's code: a LOINC code, or a code system and the code there
#[derive(Clone, PartialEq, Eq, Hash)]
pub enum Coded {
    Loinc(String),
    Other(String, String),
}

/// One lab or vital series as it is collected
#[derive(Default)]
pub struct Series {
    pub unit: String,
    /// Each point with its time
    pub points: Vec<(String, Value)>,
    /// The time and the text of each result that is no number
    pub texts: Vec<(String, String)>,
    pub loinc: Option<String>,
    pub code: Option<(String, String)>,
    /// What it was measured in, where its name doesn't say it is the listed test
    pub apart: String,
    /// The panels its results were in, each with how often
    pub panels: IndexMap<String, usize>,
}

/// One event to add
#[derive(Default)]
pub struct Record<'a> {
    pub t: &'a str,
    pub kind: &'a str,
    pub title: &'a str,
    pub sub: &'a str,
    pub detail: Option<Object>,
    pub end: Option<&'a str>,
    pub key: Option<String>,
    /// What else it says; a field with nothing in it is left out
    pub extra: Vec<(&'static str, Value)>,
}

/// The codes and units one result has been seen with
#[derive(Default)]
struct Had {
    codes: HashSet<Option<Coded>>,
    units: HashSet<String>,
    both: HashSet<(Option<Coded>, String)>,
}

impl Had {
    /// Whether one of them is of the same test: its code the same or not given on either side, and its unit likewise
    fn holds(&self, code: Option<&Coded>, unit: &str) -> bool {
        let Some(code) = code else {
            return if unit.is_empty() {
                !self.units.is_empty()
            } else {
                self.units.contains("") || self.units.contains(unit)
            };
        };
        [None, Some(code.clone())].into_iter().any(|code| {
            if unit.is_empty() {
                self.codes.contains(&code)
            } else {
                self.both.contains(&(code.clone(), String::new()))
                    || self.both.contains(&(code, unit.to_owned()))
            }
        })
    }
}

/// An entry its record withdraws (nullified, entered in error or negated), so that a reader of several visits' records
/// drops the older copy too
#[derive(Clone, PartialEq, Eq)]
pub struct Withdrawal {
    /// "med", "problem", "allergy", "immunization" or "family"
    pub kind: &'static str,
    pub key: Option<String>,
    /// Its name in lower case, its spaces collapsed
    pub name: String,
    /// The day it is said of; none where it is said of the name whatever the date (a negated entry)
    pub day: Option<String>,
}

/// The records of the documents read so far
#[derive(Default)]
pub struct Out {
    pub events: Vec<Object>,
    /// By the event's id
    pub details: BTreeMap<usize, Object>,
    pub labs: IndexMap<String, Series>,
    pub problems: Vec<Object>,
    /// By the minute: the time, the pounds and the source
    pub weights: BTreeMap<String, (String, f64, String)>,
    pub family: Vec<Object>,
    pub warnings: Vec<Warning>,
    /// Keys that more than one entry asked for
    pub shared: HashSet<String>,
    /// Readings in a unit that isn't known: what was measured, the unit, when and the value
    pub odd_units: HashSet<[String; 4]>,
    /// Results the laboratory never made, or took back
    pub left_out: usize,
    pub withdrawn: Vec<Withdrawal>,
    pub notes: Notes,
    /// Keys are kept as asked for: whoever takes the events gives them their keys
    pub(in crate::import) raw_keys: bool,
    /// The id of the event added last
    last_id: usize,
    keys: Unique,
    seen_results: HashMap<[String; 3], Had>,
    /// The visits read, by the time to the minute and the title
    pub(super) seen_visits: HashSet<(String, String)>,
    /// The medicines read, by day and name, and with their instructions
    pub(super) seen_meds: HashSet<(String, String, Option<String>)>,
    /// The problems and allergies read: name, date, and the status or the note
    pub(super) seen_problems: HashSet<(String, Option<String>, Option<String>)>,
    pub(super) seen_immunizations: HashSet<(String, String)>,
    pub(super) seen_family: HashSet<String>,
}

/// A text value
pub(super) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// A text value, or none for ""
pub(super) fn some(s: &str) -> Value {
    if s.is_empty() { Value::Null } else { text(s) }
}

/// A count, or none for 0
pub(super) fn count(n: usize) -> Value {
    if n == 0 {
        Value::Null
    } else {
        Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
    }
}

/// A number as it is charted: one with nothing after the point as a whole number, where it is not too large
pub(super) fn charted(x: Option<Number>) -> Value {
    match x {
        None => Value::Null,
        Some(n) if n.whole || (n.value.fract() == 0.0 && n.value.abs() < 1e15) => whole(n.value),
        Some(n) => Value::Float(n.value),
    }
}

/// A record of these fields, in this order
pub(super) fn object(fields: Vec<(&'static str, Value)>) -> Object {
    fields.into_iter().map(|(k, v)| (Key::from(k), v)).collect()
}

/// What a value takes beside its own place. A record's names are fixed texts and take nothing.
pub(in crate::import) fn heap(value: &Value) -> usize {
    match value {
        Value::Str(s) => block(s.capacity()),
        Value::Int(Int::Big(digits)) => block(digits.len()),
        Value::Array(items) => {
            block(items.capacity() * size_of::<Value>()) + items.iter().map(heap).sum::<usize>()
        }
        Value::Object(fields) => heap_fields(fields),
        _ => 0,
    }
}

/// [`heap`] of a record
fn heap_fields(fields: &Object) -> usize {
    block(fields.len() * size_of::<(Key, Value)>())
        + fields.iter().map(|(_, value)| heap(value)).sum::<usize>()
}

/// Adds `key` to those read, and says whether it is new; `bytes` are what its texts take
pub(super) fn new_to<K: Eq + Hash>(
    read: &mut HashSet<K>,
    key: K,
    bytes: usize,
    b: &mut Budget,
) -> Result<bool, Stop> {
    if read.contains(&key) {
        return Ok(false);
    }
    b.hold(bytes + 2 * size_of::<K>())?;
    read.insert(key);
    Ok(true)
}

/// Adds a problem or a relative to its list
pub(super) fn keep(list: &mut Vec<Object>, record: Object, b: &mut Budget) -> Result<(), Stop> {
    // its key is kept a second time, among those taken
    let key = match record.get("key") {
        Some(Value::Str(key)) => key.len(),
        _ => 0,
    };
    b.hold(heap_fields(&record) + block(key) + RESULT_BYTES)?;
    list.push(record);
    Ok(())
}

/// The days noted since there were `from` of them are kept
pub(in crate::import) fn hold_noted(
    seen: &[String],
    from: usize,
    b: &mut Budget,
) -> Result<(), Stop> {
    for day in seen.iter().skip(from) {
        b.hold(block(day.capacity()) + 2 * size_of::<String>())?;
    }
    Ok(())
}

impl Out {
    /// A warning is added: its memory is held
    pub(super) fn warn(&mut self, said: String, b: &mut Budget) -> Result<(), Stop> {
        b.hold(block(said.capacity()) + 2 * size_of::<Warning>())?;
        self.warnings.push(Warning::Plain(said));
        Ok(())
    }

    /// The time of an element's effectiveTime, noting a day that isn't on the calendar
    pub(super) fn when(
        &mut self,
        el: Element,
        which: &'static str,
        b: &mut Budget,
    ) -> Result<Option<String>, Stop> {
        let noted = self.notes.impossible.len();
        let t = when(el, which, &mut self.notes.impossible);
        hold_noted(&self.notes.impossible, noted, b)?;
        Ok(t)
    }

    /// Notes an entry its record withdraws; `day` is none where it is said of the name whatever the date
    pub(super) fn withdraw(
        &mut self,
        kind: &'static str,
        key: Option<&str>,
        name: &str,
        day: Option<&str>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let name = lower(&join_words(name));
        let key = key.map(str::to_owned);
        let day = day.map(|day| start(day, 10).to_owned());
        let texts = block(name.capacity())
            + block(key.as_ref().map_or(0, String::len))
            + block(day.as_ref().map_or(0, String::len));
        b.hold(texts + 2 * size_of::<Withdrawal>())?;
        self.withdrawn.push(Withdrawal {
            kind,
            key,
            name,
            day,
        });
        Ok(())
    }

    /// `key`, or where another record has it a hash of `fields`; a number after it for the same content again
    pub fn unique(&mut self, key: String, fields: &[Field]) -> String {
        let taken = self.keys.take(key.clone(), Some(&hash_key(fields)));
        if taken.held {
            self.shared.insert(key);
        }
        taken.key
    }

    /// Adds an event and gives its id; none without a time
    pub fn add(&mut self, record: Record, b: &mut Budget) -> Result<Option<usize>, Stop> {
        if record.t.is_empty() {
            return Ok(None);
        }
        self.last_id += 1;
        let id = self.last_id;
        let mut event = vec![
            ("id", count(id)),
            ("t", text(record.t)),
            ("k", text(record.kind)),
            ("title", text(record.title)),
            ("sub", text(record.sub)),
        ];
        if let Some(key) = record.key.filter(|key| !key.is_empty()) {
            let fields = [record.t, record.kind, record.title, record.sub].map(Field::Text);
            let key = if self.raw_keys {
                key
            } else {
                self.unique(key, &fields)
            };
            event.push(("key", Value::Str(key)));
        }
        if let Some(end) = record.end.filter(|end| !end.is_empty()) {
            event.push(("end", text(end)));
        }
        event.extend(record.extra.into_iter().filter(|(_, value)| match value {
            Value::Null => false,
            Value::Str(s) => !s.is_empty(),
            Value::Array(items) => !items.is_empty(),
            _ => true,
        }));
        let event = object(event);
        // its places among the events, their details and the keys are part of the constant
        b.hold(heap_fields(&event) + RESULT_BYTES)?;
        self.events.push(event);
        if let Some(detail) = record.detail.filter(|detail| !detail.is_empty()) {
            b.hold(heap_fields(&detail))?;
            self.details.insert(id, detail);
        }
        Ok(Some(id))
    }

    /// The series of a test, named as the list names it when it knows it. `code` is the code system and code where the
    /// code isn't LOINC. The same test in another unit has a series of its own.
    pub fn series(
        &mut self,
        names: &LabNames,
        test: &str,
        unit: &str,
        code: Option<&Coded>,
        panel: &str,
        b: &mut Budget,
    ) -> Result<(String, &mut Series), Stop> {
        let loinc = match code {
            Some(Coded::Loinc(loinc)) => Some(loinc.clone()),
            _ => None,
        };
        let said = names.specimen_said(test, &[panel], None);
        let mut name = names.series(test, loinc.as_deref().unwrap_or_default(), &[panel], None);
        let apart = if names.told_by_specimen(&name) {
            said
        } else {
            String::new()
        };
        let even = |unit: &str| lower(&unit.replace(' ', ""));
        if let Some(series) = self.labs.get(&name)
            && !unit.is_empty()
            && !series.unit.is_empty()
            && even(&series.unit) != even(unit)
        {
            name = format!("{name} ({unit})");
        }
        if !self.labs.contains_key(&name) {
            // its name is kept beside it and in what the data lists
            b.hold(SERIES_BYTES + 2 * block(name.len()))?;
        }
        let series = self.labs.entry(name.clone()).or_insert_with(|| Series {
            unit: unit.to_owned(),
            apart,
            ..Series::default()
        });
        if series.loinc.is_none() {
            series.loinc = loinc;
        }
        if series.code.is_none()
            && let Some(Coded::Other(system, code)) = code
        {
            series.code = Some((system.clone(), code.clone()));
        }
        Ok((name, series))
    }

    /// Whether this result has been read before: the same time to the minute, name and value, and no other test's by
    /// its code or unit. Where it hasn't, it is noted.
    pub(super) fn had(&mut self, at: [String; 3], code: Option<Coded>, unit: &str) -> bool {
        let had = self.seen_results.entry(at).or_default();
        if had.holds(code.as_ref(), unit) {
            return true;
        }
        had.codes.insert(code.clone());
        had.units.insert(unit.to_owned());
        had.both.insert((code, unit.to_owned()));
        false
    }
}
