//! A summary of records of which something couldn't be read: nothing in it says plainly that there is none

use pycompat::json::{Value, truthy};

use super::{CYCLE_SECTION, NOT_ALL, NOT_WHOLE, said, sections};
use crate::snapshot::records::Map;

fn empty(value: Option<&Value>) -> bool {
    match value {
        Some(Value::Array(items)) => items.is_empty(),
        _ => false,
    }
}

/// Puts "unread" in the summary, and in place of every plain "none" that isn't a block of measures' own
/// ([`crate::body::measures::Block::not_all`]): the allergies' "empty" and "nka", and "none_out". A section with nothing in it that has no line of its own is named in "empty".
pub(super) fn say(out: &mut Map) {
    out.insert("unread", said(NOT_WHOLE));
    if let Some(Value::Object(allergies)) = out.get_mut("allergies") {
        let none = empty(allergies.get("rows"));
        allergies.insert("nka", said(""));
        allergies.insert("nka_src", said(""));
        allergies.insert("empty", said(if none { NOT_ALL } else { "" }));
    }
    // how many came with no reference range is counted of those that could be read
    out.remove("no_range");
    if empty(out.get("out_of_range")) {
        let mut none = NOT_ALL.to_owned();
        sections::besides(out, &mut none);
        out.insert("none_out", said(none));
    }

    let mut none = Map::new();
    let mut no = |id: &'static str| none.insert(id, said(NOT_ALL));
    if let Some(Value::Object(conditions)) = out.get("conditions")
        && empty(conditions.get("current"))
        && empty(conditions.get("other"))
        && !conditions.get("more").is_some_and(truthy)
    {
        no("conditions");
    }
    for id in ["trends", "medications", "family", "appointments"] {
        if empty(out.get(id)) {
            no(id);
        }
    }
    if let Some(Value::Object(prep)) = out.get("prep")
        && ["questions", "notes", "mention"]
            .iter()
            .all(|key| empty(prep.get(key)))
    {
        no("prep");
    }
    if let Some(Value::Object(results)) = out.get("results")
        && !results.get("since").is_some_and(truthy)
    {
        no("results");
    }
    // the cycle records are the one section of the extra ones
    if let Some(Value::Array(extra)) = out.get("extra")
        && let Some(Value::Object(cycle)) = extra.first()
        && empty(cycle.get("rows"))
    {
        no(CYCLE_SECTION.0);
    }
    out.insert("empty", Value::Object(none));
}
