//! The records as the page is given them

use pycompat::json::{self, Style, Value};

use crate::assemble::Assembled;
use crate::base::kinds;
use crate::calc::units;
use crate::error::LogicError;
use crate::meds::doses::Dose;
use crate::own::journal;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;

/// `json.dumps(…, separators=(",", ":"), ensure_ascii=False)`
const STYLE: Style = Style {
    ascii: false,
    sort_keys: false,
    compact: true,
};

fn put(value: &Value, out: &mut String) {
    out.push_str(&json::write(value, STYLE));
}

/// `items` between `open` and `close`, each written by `one`, a comma between two
fn joined<T>(
    out: &mut String,
    (open, close): (char, char),
    items: impl IntoIterator<Item = T>,
    mut one: impl FnMut(T, &mut String),
) {
    out.push(open);
    for (at, item) in items.into_iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        one(item, out);
    }
    out.push(close);
}

fn key(key: &str, out: &mut String) {
    put(&Value::Str(key.to_owned()), out);
    out.push(':');
}

/// A record's details whose rows the page reads without the record opened, and how much of them: all of a lab day's,
/// and of an immunization what the Overview lists, saying that it is cut short
fn listed(details: &Value) -> Option<Value> {
    let Value::Object(held) = details else {
        return None;
    };
    let Some(Value::Str(kind)) = held.get("type") else {
        return None;
    };
    match kind.as_str() {
        "labday" => Some(details.clone()),
        "immunization" => {
            let mut out = Map::new();
            out.insert("type", Value::Str(kind.clone()));
            for field in ["dose", "where", "performer"] {
                if let Some(value) = held.get(field) {
                    out.insert(field, value.clone());
                }
            }
            out.insert("partial", Value::Bool(true));
            Some(Value::Object(out))
        }
        _ => None,
    }
}

/// The records as JSON, one part at a time, so that no second copy of them all is made. `page`: as the page is given
/// them.
fn written(records: &Records, doses: &[Dose], page: bool) -> Vec<u8> {
    let mut out = String::new();
    let parts = records
        .rest
        .iter()
        .filter(|(name, _)| name.as_str() != "doses" || !doses.is_empty());
    let object = |map: Map, out: &mut String| put(&Value::Object(map), out);
    joined(&mut out, ('{', '}'), parts, |(name, value), out| {
        key(name.as_str(), out);
        match name.as_str() {
            "events" => joined(out, ('[', ']'), &records.events, |event, out| {
                let one = std::slice::from_ref(event);
                // a result is listed only under its lab day
                let mut event = if page {
                    kinds::listed(one)
                } else {
                    one.to_vec()
                };
                if let Some(event) = event.pop() {
                    object(event.write(), out);
                }
            }),
            "details" if page => {
                let shown = records
                    .details
                    .iter()
                    .filter_map(|(event, held)| Some((event, listed(held)?)));
                joined(out, ('{', '}'), shown, |(event, held), out| {
                    key(event.as_str(), out);
                    put(&held, out);
                });
            }
            "details" => joined(out, ('{', '}'), &records.details, |(event, held), out| {
                key(event.as_str(), out);
                put(held, out);
            }),
            "labs" => joined(out, ('[', ']'), &records.labs, |series, out| {
                object(series.clone().write(), out);
            }),
            "costs" => joined(out, ('[', ']'), &records.costs, put),
            "doses" => joined(out, ('[', ']'), doses, |dose, out| {
                object(dose.write(), out)
            }),
            _ => put(value, out),
        }
    });
    out.into_bytes()
}

impl Assembled {
    /// What the page is given: a lab result is listed only under its lab day, and of the records' details only those
    /// whose rows it reads without one opened. Made when first asked for.
    pub fn page(&self) -> &[u8] {
        self.page
            .get_or_init(|| written(&self.records, &self.doses, true).into_boxed_slice())
    }

    /// The whole records as JSON, with every record's details
    pub fn whole(&self) -> Vec<u8> {
        written(&self.records, &self.doses, false)
    }

    /// One record's details as JSON, if it has any
    pub fn details(&self, event: i64) -> Option<String> {
        let held = self.records.details.get(&event.to_string());
        held.map(|held| json::write(held, STYLE))
    }
}

/// What the page is given where nothing is imported: the journal's entries, and the watch's days where `watch` says
/// there are files of them. None where there is neither.
pub fn journal_only(
    rows: &Rows,
    ctx: &Ctx<'_>,
    watch: bool,
) -> Result<Option<Vec<u8>>, LogicError> {
    let entries = journal::listing(rows)?;
    if entries.is_empty() && !watch {
        return Ok(None);
    }
    let mut rest = Map::new();
    rest.insert("imports", Value::Object(Map::new()));
    rest.insert("events", Value::Array(Vec::new()));
    rest.insert("details", Value::Object(Map::new()));
    rest.insert("labs", Value::Array(Vec::new()));
    rest.insert("costs", Value::Array(Vec::new()));
    rest.insert("journal", Value::Array(entries));
    rest.insert("labNames", Value::Object(Map::new()));
    let mut records = Records {
        rest,
        ..Records::default()
    };
    units::annotate(&mut records, &ctx.shelf.labs);
    Ok(Some(written(&records, &[], true)))
}
