//! The visit summary's medications: each listing taken now, as the page's list of medications shows them

use pycompat::date::Date;
use pycompat::json::Value;

use crate::meds::list::{Med, taken_now};
use crate::snapshot::records::Map;

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// The rows of the current medications, those of one medication together, by name
pub fn current(medications: &[Med], today: Date) -> Vec<Map> {
    let row = |taken: crate::meds::list::TakenNow| {
        let mut row = Map::new();
        row.insert("name", text(&taken.name));
        row.insert("instructions", text(&taken.instructions));
        row.insert("since", text(&taken.since));
        row.insert("source", text(&taken.source));
        if let Some(note) = taken.note {
            row.insert("listed", text(&taken.listed));
            row.insert("note", text(note));
            if taken.more {
                row.insert("more", Value::Bool(true));
            }
        }
        row
    };
    taken_now(medications, today).into_iter().map(row).collect()
}

/// "medications" and, where something is to be said of them, "medications_note"
pub(super) fn section(medications: &[Med], now: Date, out: &mut Map) {
    let mut rows = current(medications, now);
    let mut notes: Vec<String> = Vec::new();
    for row in &mut rows {
        if let Some(Value::Str(note)) = row.remove("note")
            && !notes.contains(&note)
        {
            notes.push(note);
        }
    }
    out.insert(
        "medications",
        Value::Array(rows.into_iter().map(Value::Object).collect()),
    );
    if !notes.is_empty() {
        out.insert("medications_note", Value::Str(notes.join(" ")));
    }
}
