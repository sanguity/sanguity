//! Names the rows and records go by

use std::collections::BTreeSet;

use pycompat::json::{Int, Value};

use crate::Edition;
use crate::snapshot::records::Event;

/// `imports.format` of a data file
pub const FORMAT: &str = "sanguity-data";
/// What an import's profile-wide lists never give: it is worked out
pub const SERVED: [&str; 27] = [
    "imports",
    "edits",
    "same",
    "possible",
    "journal",
    "medications",
    "oop",
    "reminders",
    "doses",
    "supply",
    "hiddenMeds",
    "medEntries",
    "corrections",
    "costPlans",
    "costBills",
    "hiddenFamily",
    "familyEntries",
    "insurance",
    "followups",
    "requests",
    "labNames",
    "docCatalog",
    "docTags",
    "docLinks",
    "docRules",
    "prep",
    "appeals",
];
/// On a result's details: `[import, time]` of the lab event each row came in, where not its own
pub const ROWS_FROM: &str = "rowsFrom";
/// On an event: `[import, time]` of the lab events merged into it
pub const FOLDED: &str = "folded";
/// On a series: the lab day each result is on, where a fixed date put two on one day; 0 for hidden
pub const ON_DRAW: &str = "onDraw";
/// On a series: results whose day was fixed
pub const EDITED_DAY: &str = "editedDay";
/// On an event being put together: its keys as imported
pub const IDENT: &str = "_keys";
/// Which version of its record an event or a list's entry is
pub const VER: &str = "ver";
/// On a series: the name it was saved with, where it is charted under another
pub const SAVED_AS: &str = "savedAs";
/// On a series: the names and units it came with
pub const IDENTS: &str = "_idents";
/// On a served series: the name it was charted under before it was joined to its lab
pub const JOINED_FROM: &str = "joinedFrom";
/// On a stored series: the importer a loaded export's came from
pub const SRC_FMT: &str = "src_fmt";

/// What a merge may write beside a time: an import, a time, or nothing
fn plain(value: &Value) -> bool {
    !matches!(value, Value::Array(_) | Value::Object(_))
}

/// The lab events merged into an event; on a phone only the well-formed, whatever a file has there
pub fn folded(event: &Event, edition: Edition) -> Vec<Value> {
    let Some(Value::Array(folded)) = event.rest.get(FOLDED) else {
        return Vec::new();
    };
    match edition {
        Edition::Server => folded.clone(),
        Edition::Phone => folded.iter().filter(|came| well(came)).cloned().collect(),
    }
}

/// [`folded`] of what an event held there, taken rather than copied
pub(crate) fn folded_owned(held: Option<Value>, edition: Edition) -> Vec<Value> {
    let Some(Value::Array(mut folded)) = held else {
        return Vec::new();
    };
    if edition == Edition::Phone {
        folded.retain(well);
    }
    folded
}

fn well(came: &Value) -> bool {
    match came {
        Value::Array(came) => matches!(&**came, [a, b, ..] if plain(a) && plain(b)),
        _ => false,
    }
}

/// The ids of the lab events a lab day's details list; on a phone each once, whatever a file has there
pub fn listed_ids(details: &Value, edition: Edition) -> Vec<Value> {
    let ids = match details {
        Value::Object(details) => details.get("ids"),
        _ => None,
    };
    let Some(Value::Array(ids)) = ids else {
        return Vec::new();
    };
    if edition == Edition::Server {
        return ids.clone();
    }
    let mut said = BTreeSet::new();
    let once = |id: &&Value| match id {
        Value::Str(id) => said.insert((true, id.clone())),
        Value::Int(Int::Small(n)) if *n != i64::MIN => said.insert((false, n.to_string())),
        _ => false,
    };
    ids.iter().filter(once).cloned().collect()
}

fn plain_or_null(v: &Value) -> bool {
    matches!(
        v,
        Value::Null | Value::Int(_) | Value::Bool(_) | Value::Str(_)
    )
}

/// Whether what says where a row came in does say it, as an import and a time
pub(crate) fn said_pair(pair: &Value) -> bool {
    matches!(pair, Value::Array(pair)
        if matches!(&**pair, [a, b] if plain_or_null(a) && plain_or_null(b)))
}

/// Where each of a result's rows came in, as `(import, time)`: the lab event's own, else the one merged into it whose row
/// it is
pub fn rows_from(event: &Event, details: &Value) -> Vec<(Value, Value)> {
    let list = |key: &str| match details {
        Value::Object(details) => match details.get(key) {
            Some(Value::Array(items)) => items.as_slice(),
            _ => &[],
        },
        _ => &[],
    };
    let own = |key: &str| event.get(key).map_or(Value::Null, |v| v.into_owned());
    let from = list(ROWS_FROM);
    let came = |row: usize| match from.get(row) {
        Some(Value::Array(pair)) => match &**pair {
            [import, time] if plain_or_null(import) && plain_or_null(time) => {
                (import.clone(), time.clone())
            }
            _ => (own("imp"), own("t")),
        },
        _ => (own("imp"), own("t")),
    };
    (0..list("rows").len()).map(came).collect()
}
