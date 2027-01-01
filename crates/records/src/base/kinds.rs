//! A value fit to show, and the events as a page lists them

use crate::labs::names::truthy;
use std::collections::BTreeSet;

use pycompat::json::{Int, Style, Value, py_str, write};
use pycompat::number::parse_float;
use pycompat::text::{first, strip};

use crate::Edition;
use crate::import::kinds::{Empty, FIELDS, Fields, Kind, Row, is_time};
use crate::snapshot::records::{Event, Map};

/// The characters a value kept as text is cut to (`importers.MAX_NAME`)
const MAX_NAME: usize = 4096;

/// The kinds of event a record may be; the page's others it makes itself
pub const RECORDS: [&str; 17] = [
    "lab",
    "labitem",
    "imaging",
    "study",
    "procedure",
    "immunization",
    "visit",
    "stay",
    "med",
    "document",
    "letter",
    "message",
    "appt_msg",
    "auto_msg",
    "claim",
    "rx",
    "contact",
];

/// The parts of a record a stored value may be
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Part {
    Event,
    Detail,
    Series,
    Point,
    TextPoint,
    Cost,
    Watch,
    Meta,
}

fn number(v: &Value) -> bool {
    matches!(v, Value::Int(_) | Value::Float(_) | Value::Decimal(..))
}

/// A list of texts alone, its words joined
fn words(v: &Value) -> Option<String> {
    let Value::Array(items) = v else { return None };
    let texts: Option<Vec<&str>> = items
        .iter()
        .map(|item| match item {
            Value::Str(text) => Some(text.as_str()),
            _ => None,
        })
        .collect();
    Some(texts.filter(|texts| !texts.is_empty())?.join(" "))
}

/// A value stored where text goes, as text: a list of texts' words joined, anything else as JSON writes it
pub fn as_text(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: false,
    };
    let text = words(value).unwrap_or_else(|| write(value, style));
    first(&text, MAX_NAME).to_owned()
}

/// What a value becomes that a list reads once: equal texts, and equal numbers however they are written
fn one(v: &Value) -> (bool, String) {
    match v {
        Value::Str(text) => (true, text.clone()),
        // adding 0.0 takes the sign off a zero
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 => {
            (false, format!("{:.0}", x + 0.0))
        }
        other => (false, py_str(other)),
    }
}

/// How a value is read, and how many values were left out of it
struct Reading<'a> {
    edition: Edition,
    left: &'a mut usize,
}

impl Reading<'_> {
    fn leave<T>(&mut self) -> Option<T> {
        *self.left = self.left.saturating_add(1);
        None
    }

    /// `v` as `kind` has it; None where it is left out. As deep as the table is, not as `v` is.
    fn value(&mut self, kind: Kind, v: Value) -> Option<Value> {
        let text = matches!(v, Value::Str(_));
        let holds = match kind {
            Kind::Phones(of) if self.edition == Edition::Phone => return self.value(*of, v),
            Kind::Phones(_) | Kind::Any => true,
            Kind::Code => text,
            Kind::Key | Kind::OwnKey => match &v {
                // an empty key is none, and nothing is left out for it
                Value::Str(key) if strip(key).is_empty() => return None,
                _ => text,
            },
            Kind::Text | Kind::Value if number(&v) => return Some(Value::Str(as_text(&v))),
            Kind::Text | Kind::Value => text,
            Kind::Name if !text => return Some(Value::Str(as_text(&v))),
            Kind::Name => true,
            Kind::When if words(&v).is_some() => return Some(Value::Str(as_text(&v))),
            Kind::When => text,
            Kind::Count if matches!(v, Value::Bool(_)) => {
                return Some(Value::Int(Int::Small(i64::from(v == Value::Bool(true)))));
            }
            Kind::Number | Kind::Count => match &v {
                Value::Str(said) => {
                    return match parse_float(said).filter(|x| x.is_finite()) {
                        Some(x) => Some(Value::Float(x)),
                        None => self.leave(),
                    };
                }
                _ => number(&v),
            },
            Kind::Measure => number(&v) || matches!(v, Value::Array(_)),
            Kind::Flag => matches!(v, Value::Bool(_) | Value::Int(_)),
            Kind::Shown => text || number(&v),
            Kind::Yes => text || matches!(v, Value::Bool(_) | Value::Int(_)),
            Kind::Day | Kind::Time | Kind::End => return self.date(kind, v),
            Kind::Items(of) => return self.items(*of, v),
            Kind::Once(of) => {
                let Some(Value::Array(mut items)) = self.items(*of, v) else {
                    return None;
                };
                let mut said = BTreeSet::new();
                items.retain(|item| said.insert(one(item)));
                return Some(Value::Array(items));
            }
            Kind::Alone(of) => {
                let v = match v {
                    Value::Str(said) if !strip(&said).is_empty() => {
                        let said = Value::Str(said);
                        Value::Array(vec![match of {
                            Kind::Fields(_) => {
                                Value::Object([("name", said)].into_iter().collect())
                            }
                            _ => said,
                        }])
                    }
                    other => other,
                };
                return self.items(*of, v);
            }
            Kind::Row(row) => return self.row(row, v),
            Kind::Fields(fields) => return self.fields(fields, v),
            Kind::Named(of) => {
                let Value::Object(map) = v else {
                    return self.leave();
                };
                let mut out = Map::new();
                for (key, item) in map.into_iter() {
                    let item = match item {
                        Value::Null => Some(Value::Null),
                        item => self.value(*of, item),
                    };
                    if let Some(item) = item {
                        out.insert(key.as_str().to_owned(), item);
                    }
                }
                return Some(Value::Object(out));
            }
        };
        if holds { Some(v) } else { self.leave() }
    }

    /// A date: what only begins with one is read as the date
    fn date(&mut self, kind: Kind, v: Value) -> Option<Value> {
        let Value::Str(said) = v else {
            return self.leave();
        };
        // a year, or a year and month, is no day
        let holds =
            |s: &str| !(matches!(kind, Kind::Day) && matches!(s.len(), 4 | 7)) && is_time(s);
        if holds(&said) {
            return Some(Value::Str(said));
        }
        let day = first(&said, 10);
        if day.len() < said.len() && holds(day) {
            return Some(Value::Str(day.to_owned()));
        }
        self.leave()
    }

    /// A list of one kind of thing, without what holds nothing or can't be read
    fn items(&mut self, of: Kind, v: Value) -> Option<Value> {
        let Value::Array(items) = v else {
            return self.leave();
        };
        let items = items.into_iter().filter(|item| *item != Value::Null);
        Some(Value::Array(
            items.filter_map(|item| self.value(of, item)).collect(),
        ))
    }

    fn row(&mut self, row: &Row, v: Value) -> Option<Value> {
        let Value::Array(mut items) = v else {
            return self.leave();
        };
        if row.must.iter().any(|&at| at >= items.len()) {
            return self.leave();
        }
        let left = *self.left;
        for (at, (held, (_, kind))) in items.iter_mut().zip(row.cells).enumerate() {
            let read = match std::mem::replace(held, Value::Null) {
                Value::Null => None,
                item => self.value(*kind, item),
            };
            match read {
                Some(item) if item != Value::Null => *held = item,
                _ if row.must.contains(&at) => {
                    // the row is one thing left out, not each of its places
                    *self.left = left;
                    return self.leave();
                }
                _ if row.blank && at < row.least => *held = Value::Str(String::new()),
                _ => {}
            }
        }
        if items.len() < row.least {
            items.resize(row.least, Value::Str(String::new()));
        }
        Some(Value::Array(items))
    }

    fn fields(&mut self, fields: &Fields, v: Value) -> Option<Value> {
        let Value::Object(map) = v else {
            return self.leave();
        };
        let type_of = match map.get("type") {
            Some(Value::Str(said)) => said.clone(),
            _ => String::new(),
        };
        let more = fields.by.iter().find(|(by, _)| *by == type_of);
        let more = more.map_or(&[][..], |(_, more)| more);
        let mut out = Map::new();
        for (key, item) in map.into_iter() {
            let key = key.as_str();
            let mut kinds = more.iter().chain(fields.fields);
            let item = match kinds.find(|(name, _)| *name == key) {
                Some((_, Kind::OwnKey)) if item == Value::Null => None,
                Some((_, kind)) if item != Value::Null => self.value(*kind, item),
                _ => Some(item),
            };
            if let Some(item) = item {
                out.insert(key.to_owned(), item);
            }
        }
        let by_type = fields.empty_by.iter().find(|(by, _)| *by == type_of);
        let by_type = by_type.map_or(&[][..], |(_, empty)| empty);
        for (key, empty) in fields.empty.iter().chain(by_type) {
            if matches!(out.get(key), None | Some(Value::Null)) {
                let empty = match empty {
                    Empty::Text => Value::Str(String::new()),
                    Empty::List => Value::Array(Vec::new()),
                };
                out.insert(*key, empty);
            }
        }
        Some(Value::Object(out))
    }
}

/// A stored value as its kind has it read: what the kind allows as it is, the rest left out, or kept as text or a number
/// where that loses nothing. None where nothing of it can be shown.
pub fn shown(kind: Kind, value: Value, edition: Edition) -> Option<Value> {
    let mut left = 0;
    let mut reading = Reading {
        edition,
        left: &mut left,
    };
    match value {
        Value::Null => None,
        value => reading.value(kind, value),
    }
}

impl Part {
    /// Its name in the table of kinds
    fn name(self) -> &'static str {
        match self {
            Part::Event => "event",
            Part::Detail => "detail",
            Part::Series => "series",
            Part::Point => "point",
            Part::TextPoint => "text point",
            Part::Cost => "cost",
            Part::Watch => "watch",
            Part::Meta => "meta",
        }
    }

    /// Whether the app keeps a key of this name in the part for its own notes, which a stored value says nothing by
    fn noted(self, key: &str) -> bool {
        match self {
            Part::Event => key.starts_with('_') || key == "keyDoc" || key == "folded",
            Part::Meta => key.starts_with('_'),
            Part::Detail => key == "same",
            _ => false,
        }
    }
}

/// A result's details without the rows that aren't lists, nor what is kept beside them, row by row
fn rows_kept(map: &mut Map, left: &mut usize) {
    let Some(Value::Array(rows)) = map.get("rows") else {
        return;
    };
    let keep: Vec<bool> = rows.iter().map(|r| matches!(r, Value::Array(_))).collect();
    if keep.iter().all(|&k| k) {
        return;
    }
    *left += rows
        .iter()
        .filter(|r| !matches!(r, Value::Array(_) | Value::Null))
        .count();
    for key in ["rows", "keys", "rowsFrom"] {
        if let Some(Value::Array(beside)) = map.get_mut(key)
            && beside.len() == keep.len()
        {
            let mut keep = keep.iter();
            beside.retain(|_| keep.next() == Some(&true));
        }
    }
}

/// A stored value of a part as it is read, the app's own names taken out of it first. `left` counts what was left out.
pub fn read(part: Part, value: Value, edition: Edition, left: &mut usize) -> Option<Value> {
    let value = match value {
        Value::Null => return None,
        Value::Object(map) => {
            let mut map: Map = map
                .into_iter()
                .filter(|(key, _)| !part.noted(key.as_str()))
                .map(|(key, item)| (key.as_str().to_owned(), item))
                .collect();
            if part == Part::Detail {
                rows_kept(&mut map, left);
            }
            Value::Object(map)
        }
        value => value,
    };
    let (_, kind) = FIELDS.iter().find(|(name, _)| *name == part.name())?;
    Reading { edition, left }.value(*kind, value)
}

/// A stored event's body; one that says nothing where it isn't an object
pub fn body_of(value: Value, edition: Edition, left: &mut usize) -> Map {
    if let Some(Value::Object(body)) = read(Part::Event, value, edition, left) {
        return body;
    }
    match read(Part::Event, Value::Object(Map::new()), edition, left) {
        Some(Value::Object(body)) => body,
        _ => Map::new(),
    }
}

/// An import's profile-wide lists, its costs of no event as `[place, row]` each
pub fn meta_of(value: Value, edition: Edition, left: &mut usize) -> Map {
    let Some(Value::Object(mut meta)) = read(Part::Meta, value, edition, left) else {
        return Map::new();
    };
    if let Some(costs) = meta.get_mut("costs") {
        let rows = match std::mem::replace(costs, Value::Null) {
            Value::Array(rows) => rows,
            _ => Vec::new(),
        };
        let row = |row: Value| {
            let Value::Array(pair) = row else { return None };
            let [place, cost]: [Value; 2] = pair.try_into().ok()?;
            if !matches!(place, Value::Int(_) | Value::Bool(_)) {
                return None;
            }
            let cost = read(Part::Cost, cost, edition, left)?;
            Some(Value::Array(vec![place, cost]))
        };
        *costs = Value::Array(rows.into_iter().filter_map(row).collect());
    }
    meta
}

/// An event and its details, in place, as a page can list them
pub fn listable(event: &mut Event, detail: Option<&mut Value>) {
    if !RECORDS.contains(&&*event.kind) {
        event.kind = "study".into();
    }
    if &*event.kind == "lab"
        && let Some(Value::Object(detail)) = detail
        && matches!(detail.get("ids"), None | Some(Value::Null))
    {
        detail.insert("ids", Value::Array(Vec::new()));
    }
}

/// The events as the page lists them: a result only under its lab day
pub fn listed(events: &[Event]) -> Vec<Event> {
    let one = |event: &Event| {
        let mut event = event.clone();
        if &*event.kind == "labitem" && !event.rest.get("hidden").is_some_and(truthy) {
            event.rest.insert("hidden", Value::Int(Int::Small(1)));
        }
        event
    };
    events.iter().map(one).collect()
}
