//! The events of one export with their details, none of which repeats another's key

use std::collections::HashSet;

use pycompat::json::{Int, Key, Object, Value};

use crate::import::ccda::heap;
use crate::import::limits::RESULT_BYTES;
use crate::import::shared::LeftOut;
use crate::import::{Budget, Stop, Warning};
use crate::labs::row::block;

pub(super) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

pub(super) fn number(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

pub(super) fn object(fields: Vec<(&'static str, Value)>) -> Object {
    fields.into_iter().map(|(k, v)| (Key::from(k), v)).collect()
}

/// Holds what a record of these fields takes, beside what is counted for each record
pub(super) fn held(record: Object, b: &mut Budget) -> Result<Value, Stop> {
    let record = Value::Object(record);
    b.hold(heap(&record) + RESULT_BYTES)?;
    Ok(record)
}

pub(super) struct Event<'a> {
    pub t: &'a str,
    pub kind: &'static str,
    pub title: &'a str,
    pub sub: &'a str,
    pub detail: Option<Object>,
    pub key: String,
    /// What else it says; a field that is null is left out
    pub extra: Vec<(&'static str, Value)>,
}

#[derive(Default)]
pub(super) struct Events {
    pub events: Vec<Object>,
    /// Each by its event's id
    pub details: Vec<(usize, Object)>,
    keys: HashSet<String>,
    /// Entries that repeated another exactly
    pub repeated: usize,
}

impl Events {
    /// Adds an event and gives its id; none for a key another has, which is counted
    pub fn add(&mut self, event: Event, b: &mut Budget) -> Result<Option<usize>, Stop> {
        if self.keys.contains(&event.key) {
            self.repeated += 1;
            return Ok(None);
        }
        b.hold(block(event.key.len()))?;
        self.keys.insert(event.key.clone());
        let id = self.events.len() + 1;
        let mut fields = vec![
            ("id", number(id)),
            ("t", text(event.t)),
            ("k", text(event.kind)),
            ("title", text(event.title)),
            ("sub", text(event.sub)),
        ];
        let extra = event.extra.into_iter();
        fields.extend(extra.filter(|(_, value)| *value != Value::Null));
        fields.push(("key", Value::Str(event.key)));
        let record = Value::Object(object(fields));
        b.hold(heap(&record) + RESULT_BYTES)?;
        if let Value::Object(record) = record {
            self.events.push(record);
        }
        if let Some(detail) = event.detail.filter(|detail| !detail.is_empty()) {
            let detail = Value::Object(detail);
            b.hold(heap(&detail))?;
            if let Value::Object(detail) = detail {
                self.details.push((id, detail));
            }
        }
        Ok(Some(id))
    }
}

/// What is made of one export as it is read
pub(super) struct Made {
    pub events: Events,
    pub warnings: Vec<Warning>,
    pub left: LeftOut,
    /// The days the files give that aren't on the calendar
    pub seen: Vec<String>,
}
