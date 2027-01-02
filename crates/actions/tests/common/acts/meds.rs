//! The recorded requests of the area `meds`

use std::sync::Arc;

use actions::ActionError;
use actions::meds::reminders::{self, Amount, Line, Saved, Switch};
use pycompat::json::{Int, Object, Value};
use store::error::StoreError;
use store::rows::people::profiles;

use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

const DOSES: &str = "logging doses";
const LIST: &str = "the medication list";
const SUPPLY: &str = "a medication's supply";

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    ("GET medications/doses", DOSES),
    ("POST medications/doses", DOSES),
    ("PUT medications/doses/{}", DOSES),
    ("DELETE medications/doses/{}", DOSES),
    ("GET medications/entries", LIST),
    ("POST medications/own", LIST),
    ("PUT medications/own/{}", LIST),
    ("DELETE medications/own/{}", LIST),
    ("PUT medications/listed", LIST),
    ("PUT medications/hidden", LIST),
    ("POST medications/stopped", LIST),
    ("POST medications/again", LIST),
    ("PUT medications/taking", LIST),
    ("PUT medications/supply", SUPPLY),
    ("POST medications/supply/counts", SUPPLY),
    ("DELETE medications/supply/counts/{}", SUPPLY),
    // other areas' actions
    ("POST edits", "corrections"),
    ("DELETE edits/{}", "corrections"),
    ("POST journal", "the journal"),
    ("POST documents/{}/links", "documents"),
    // what a case changes of the world the next steps run in
    ("do 15 counts of October", "a row written as it is"),
    ("do a stronger listing arrives, stopped", "imports"),
    ("do fictionol listed again", "imports"),
    ("do more records arrive", "imports"),
    ("do the records' import is undone", "imports"),
    ("do the phone sends a dose", "the receiver"),
    ("do the phone sends doses", "the receiver"),
    ("do the editor's dates.format is dmy", "settings"),
    ("do the editor's dates.format is mdy", "settings"),
    ("do the editor's dates.format is ymd", "settings"),
    ("do the editor's dates.timeZone is America/{}", "settings"),
    ("do the editor's dates.timeZone is Asia/{}", "settings"),
    ("do the editor's dates.timeZone is Pacific/{}", "settings"),
];

const DOES: &[(&str, Does)] = &[
    ("GET medications/reminders", list),
    ("POST medications/reminders", add),
    ("PUT medications/reminders/{}", change),
    ("PATCH medications/reminders/{}", switch),
    ("DELETE medications/reminders/{}", remove),
];

const SHAPE: &str = "the route reads the shape of what was sent";

/// The steps whose request isn't of the shape its route takes
const ROUTES: &[(&str, &str)] = &[
    ("acts/shapes step 4", SHAPE),
    ("acts/shapes step 5", SHAPE),
    ("acts/shapes step 13", SHAPE),
    ("acts/shapes step 14", SHAPE),
    ("acts/shapes step 15", SHAPE),
    ("acts/shapes step 16", SHAPE),
    ("acts/shapes step 17", SHAPE),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        routes: ROUTES,
        ..Area::new(|| Arc::new(Refusing))
    }
}

fn pairs(list: Vec<(&str, Value)>) -> Value {
    let pairs = list.into_iter().map(|(k, v)| (k.to_owned(), v));
    Value::Object(pairs.collect())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn sent(at: &At<'_>) -> Object {
    match at.body() {
        Value::Object(map) => map,
        _ => Object::new(),
    }
}

fn word(map: &Object, key: &str) -> Option<String> {
    match map.get(key) {
        Some(Value::Str(said)) => Some(said.clone()),
        _ => None,
    }
}

fn words(map: &Object, key: &str) -> Vec<String> {
    let Some(Value::Array(items)) = map.get(key) else {
        return Vec::new();
    };
    let said = items.iter().filter_map(|item| match item {
        Value::Str(said) => Some(said.clone()),
        _ => None,
    });
    said.collect()
}

fn yes(map: &Object, key: &str) -> Option<bool> {
    match map.get(key) {
        Some(Value::Bool(yes)) => Some(*yes),
        _ => None,
    }
}

/// A number as the route reads it: on and off and a text of one too
fn number(value: Option<&Value>) -> Option<f64> {
    match value? {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        Value::Bool(yes) => Some(f64::from(u8::from(*yes))),
        Value::Str(said) => said.parse().ok(),
        _ => None,
    }
}

fn amount(value: &Value) -> Option<Amount> {
    let Value::Object(map) = value else {
        return None;
    };
    Some(Amount {
        amount: number(map.get("amount")),
        unit: word(map, "unit"),
    })
}

/// A schedule line of the JSON its route takes
pub fn line(body: &Object) -> Line {
    Line {
        med: word(body, "med").unwrap_or_default(),
        times: words(body, "times"),
        amounts: match body.get("amounts") {
            Some(Value::Array(amounts)) => Some(amounts.iter().map(amount).collect()),
            _ => None,
        },
        days: words(body, "days"),
        start: word(body, "start").unwrap_or_default(),
        until: word(body, "until"),
        tz: word(body, "tz"),
        asneeded: yes(body, "asneeded").unwrap_or(false),
        dose: body.get("dose").and_then(amount),
        on: yes(body, "on").unwrap_or(true),
    }
}

fn id(at: &At<'_>) -> i64 {
    let id = at.parts.first().and_then(|part| part.parse().ok());
    id.unwrap_or(i64::MIN)
}

/// The answer with the records' revision, as a page is told it after a change
fn stamped(at: &At<'_>, status: i64, answer: Value) -> Result<Reply, ActionError> {
    let row = at.desk.store().read(|r| profiles::get(r, at.profile));
    let row = row?.ok_or(StoreError::Constraint)?;
    let mut reply = Reply::json(status, answer);
    let rev = format!("{}.{}", row.records_rev, row.created);
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

fn list(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let listed = reminders::list(at.desk, &at.call, at.profile)?;
    let lines = Value::Array(listed.lines);
    Ok(Reply::json(200, pairs(vec![("reminders", lines)])))
}

fn saved(of: Saved) -> Vec<(&'static str, Value)> {
    let mut out = vec![("reminder", of.line), ("reminders", Value::Array(of.lines))];
    if !of.removed.is_empty() {
        let removed = of.removed.into_iter().map(int).collect();
        out.push(("removed", Value::Array(removed)));
    }
    if of.tomorrow {
        out.push(("tomorrow", Value::Bool(true)));
    }
    out
}

fn add(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = line(&sent(at));
    let done = reminders::add(at.desk, &at.call, at.profile, &sent)?.value;
    let mut answer = vec![("id", int(done.id))];
    answer.extend(saved(done));
    stamped(at, 201, pairs(answer))
}

fn change(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let was = word(&body, "was");
    let sent = line(&body);
    let (desk, call, profile) = (at.desk, &at.call, at.profile);
    let done = reminders::change(desk, call, profile, id(at), &sent, was.as_deref())?;
    stamped(at, 200, pairs(saved(done.value)))
}

fn switch(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let switch = Switch {
        on: yes(&body, "on"),
        paused: yes(&body, "paused"),
    };
    let done = reminders::switch(at.desk, &at.call, at.profile, id(at), switch)?;
    stamped(at, 200, pairs(saved(done.value)))
}

fn remove(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let id = id(at);
    reminders::remove(at.desk, &at.call, at.profile, id)?;
    let removed = Value::Array(vec![int(id)]);
    let answer = vec![("ok", Value::Bool(true)), ("removed", removed)];
    stamped(at, 200, pairs(answer))
}
