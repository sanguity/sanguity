//! Costs: what a person says and types beside the records'

pub mod appeals;
pub mod insurance;
pub mod marks;
pub mod plans;

use pycompat::json::{Int, Object, Value};
use records::assemble::Mode;
use records::snapshot::records::Records;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::people::profiles;
use store::tx::Write;

use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Kind, refused};
use crate::gate;

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

// ------------------------------------------------------------ the records beside them

/// The records as they are under the write lock: `seen`, read before it was taken, where nothing was saved since, else
/// put together again
fn as_seen(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    seen: Option<Opened>,
) -> Result<Option<Opened>, ActionError> {
    let now = profiles::records_rev(w, p)?;
    match seen {
        Some(seen) if now == Some(seen.rev.0) => Ok(Some(seen)),
        _ => d.within(w, c, p, Mode::Shown),
    }
}

/// Whether a record, its details or its amounts couldn't be read as these records were put together, or a correction of
/// one: that one isn't among them doesn't say then that there is none
fn left_out(now: Option<&Opened>) -> bool {
    now.is_some_and(|now| {
        let columns = [
            ("events", "body"),
            ("events", "detail"),
            ("events", "cost"),
            ("imports", "meta"),
        ];
        let edits = now.rows.edits.iter().any(|row| {
            let value = row.value.as_ref();
            value.is_some_and(|value| !matches!(value, Value::Object(_)))
        });
        edits || columns.iter().any(|&(t, c)| now.rows.unread.of(t, c) > 0)
    })
}

fn is_event(records: &Records, id: i64) -> bool {
    records.events.iter().any(|event| event.id == id)
}

/// The rows of Costs that are of event `id`
fn cost_rows(records: &Records, id: i64) -> impl Iterator<Item = &Object> {
    records.costs.iter().filter_map(move |row| match row {
        Value::Object(row) if row.get("id") == Some(&int(id)) => Some(row),
        _ => None,
    })
}

// ------------------------------------------------------------ rows

/// What was done on Costs to what, never what it says
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    of: &str,
    more: impl IntoIterator<Item = (&'static str, Value)>,
) -> Result<(), ActionError> {
    let mut detail = Object::from([("action", text("cost")), ("of", text(of))]);
    detail.extend(more);
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(detail))
}

// ------------------------------------------------------------ an export's

fn gone(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    refused(Kind::Gone, words)
}

#[cfg(test)]
#[path = "../../tests/unit/costs.rs"]
mod tests;
