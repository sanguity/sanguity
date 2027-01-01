//! Records requests, as `server/rec_requests.py` lists them

use std::collections::BTreeMap;

use pycompat::date::Date;
use pycompat::json::{Value, py_str};

use super::followups::shown;
use super::journal::{body_of, int, stamp};
use crate::calc::units::truthy;
use crate::snapshot::records::Map;
use crate::snapshot::rows::{RecordsRequestRow, Rows};

/// The day a response is due by the rule picked, and the day with its extension; none where it can't be worked out
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Due {
    pub first: Option<Date>,
    pub extended: Option<Date>,
}

const LAST: Date = Date {
    year: 9999,
    month: 12,
    day: 31,
};

/// `days` after `day`, or the calendar's last day where that is past either of its ends
fn after(day: Date, days: f64) -> Date {
    // more days than an integer holds, or no number at all, don't read as one and are past the end too
    let days = format!("{:.0}", days.floor()).parse::<i64>().ok(); // weakened: none is the last day, below
    days.and_then(|days| Date::from_ordinal(day.ordinal().checked_add(days)?))
        .unwrap_or(LAST)
}

/// `n` calendar months after `day`: the same day of the month, or that month's last where it has fewer
fn months(day: Date, n: u8) -> Date {
    let months = u16::from(day.month) - 1 + u16::from(n);
    let year = day.year.saturating_add(months / 12);
    let month = u8::try_from(months % 12 + 1).unwrap_or(1);
    // a year past the calendar's last has no day that reads
    (1..=day.day)
        .rev()
        .find_map(|day| Date::parse(&format!("{year:04}-{month:02}-{day:02}")))
        .unwrap_or(LAST)
}

fn number(value: Option<&Value>) -> Option<f64> {
    match value? {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Int(n) => Some(n.to_f64().unwrap_or(f64::INFINITY)),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

fn said<'a>(body: &'a Map, key: &str) -> &'a str {
    match body.get(key) {
        Some(Value::Str(text)) => text,
        _ => "",
    }
}

/// The response dates of a request
pub fn due(body: &Map) -> Due {
    let none = Due {
        first: None,
        extended: None,
    };
    let Some(sent) = Date::parse(said(body, "sent")) else {
        return none;
    };
    let both = |first, extended| Due {
        first: Some(first),
        extended: Some(extended),
    };
    match said(body, "rule") {
        "hipaa" => both(after(sent, 30.0), after(sent, 60.0)),
        "gdpr" => both(months(sent, 1), months(sent, 3)),
        _ => {
            let Some(days) = number(body.get("days")) else {
                return none;
            };
            let more = number(body.get("ext_days")).filter(|_| truthy(body.get("ext_days")));
            Due {
                first: Some(after(sent, days)),
                extended: more.map(|more| after(sent, days + more)),
            }
        }
    }
}

/// The rule picked, in words; empty where the request names none
pub fn rule_words(body: &Map) -> String {
    match (said(body, "rule"), body.get("days")) {
        ("gdpr", _) => "UK/EU GDPR, one month".to_owned(),
        ("hipaa", _) => "US HIPAA, 30 days".to_owned(),
        ("other", Some(days)) if number(Some(days)).is_some() => {
            format!("Your own rule, {} days", py_str(days))
        }
        _ => String::new(),
    }
}

/// A request as kept, with who added and changed it
fn item(r: &RecordsRequestRow) -> Map {
    let body = body_of(&r.body, "note");
    let mut out = shown(r.id, body, r.created_by, &r.created_name, r.changed_by);
    let changed_by = r.changed_name.as_deref();
    stamp(&mut out, &r.created_name, r.created, r.changed, changed_by);
    out
}

/// The profile's requests, oldest first, each with its due dates and its import. `rev` gives a row's version.
pub fn listing(rows: &Rows, rev: &dyn Fn(i64) -> String) -> Vec<Value> {
    // how many events each import brought
    let mut brought: BTreeMap<i64, i64> = BTreeMap::new();
    for event in &rows.events {
        *brought.entry(event.import_id).or_default() += 1;
    }
    let imports: BTreeMap<i64, i64> = rows.imports.iter().map(|i| (i.id, i.at)).collect();
    let text = |day: Option<Date>| Value::Str(day.map_or_else(String::new, |d| d.isoformat()));
    let listed = |r: &RecordsRequestRow| {
        let body = body_of(&r.body, "note");
        let due = due(&body);
        let mut out = shown(r.id, body, r.created_by, &r.created_name, r.changed_by);
        let extended = due.extended.filter(|_| truthy(out.get("extended")));
        out.insert("due_first", text(due.first));
        let ext = due.extended.map(|d| Value::Str(d.isoformat()));
        out.insert("due_ext", ext.unwrap_or(Value::Null));
        out.insert("due", text(extended.or(due.first)));
        let words = rule_words(&out);
        out.insert("rule_words", Value::Str(words));
        let changed_by = r.changed_name.as_deref();
        stamp(&mut out, &r.created_name, r.created, r.changed, changed_by);
        out.insert("rev", Value::Str(rev(r.id)));
        if let Some((id, at)) = r.import_id.and_then(|id| Some((id, *imports.get(&id)?))) {
            let mut import = Map::new();
            import.insert("id", int(id));
            import.insert("at", int(at));
            import.insert("records", int(brought.get(&id).copied().unwrap_or(0)));
            out.insert("import", Value::Object(import));
        }
        Value::Object(out)
    };
    rows.records_requests.iter().map(listed).collect()
}

/// The requests as kept, for an export
pub fn kept(rows: &Rows) -> Vec<Value> {
    rows.records_requests
        .iter()
        .map(|r| Value::Object(item(r)))
        .collect()
}
