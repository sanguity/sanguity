//! The recorded requests of the area `meds`

use std::sync::Arc;

use actions::meds::doses::{self, Sent};
use actions::{ActionError, Done, Kind, Said};
use pycompat::json::{Int, Object, Options, Value};
use store::error::StoreError;
use store::rows::people::profiles;

use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

const LIST: &str = "the medication list";
const LINES: &str = "schedules";
const LEFT: &str = "what is left of a supply";
const WORLD: &str = "what the next steps find";

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    ("GET medications/entries", LIST),
    ("POST medications/own", LIST),
    ("PUT medications/own/{}", LIST),
    ("DELETE medications/own/{}", LIST),
    ("PUT medications/listed", LIST),
    ("PUT medications/hidden", LIST),
    ("POST medications/stopped", LIST),
    ("POST medications/again", LIST),
    ("PUT medications/taking", LIST),
    ("GET medications/reminders", LINES),
    ("POST medications/reminders", LINES),
    ("PUT medications/reminders/{}", LINES),
    ("PATCH medications/reminders/{}", LINES),
    ("DELETE medications/reminders/{}", LINES),
    ("PUT medications/supply", LEFT),
    ("POST medications/supply/counts", LEFT),
    ("DELETE medications/supply/counts/{}", LEFT),
    ("POST edits", "what follows a rename"),
    ("DELETE edits/{}", "what follows a rename"),
    ("POST journal", "the journal"),
    ("POST documents/{}/links", "documents"),
    ("do the editor's dates.format is *", WORLD),
    ("do the editor's dates.timeZone is *", WORLD),
    ("do the phone sends a dose", WORLD),
    ("do the phone sends doses", WORLD),
    ("do the records' import is undone", WORLD),
    ("do more records arrive", WORLD),
    ("do fictionol listed again", WORLD),
    ("do a stronger listing arrives, stopped", WORLD),
    ("do 15 counts of October", WORLD),
];

const DOES: &[(&str, Does)] = &[
    ("GET medications/doses", list),
    ("POST medications/doses", log),
    ("PUT medications/doses/{}", change),
    ("DELETE medications/doses/{}", remove),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        reads: &[("POST medications/doses", "headers")],
        ..Area::new(|| Arc::new(Refusing))
    }
}

fn pairs(list: Vec<(&str, Value)>) -> Value {
    let pairs = list.into_iter().map(|(k, v)| (k.to_owned(), v));
    Value::Object(pairs.collect())
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// What a request's route answers before it asks anything
fn unprocessable(kind: &str, at: Vec<Value>, msg: &str) -> Reply {
    let mut loc = vec![text("body")];
    loc.extend(at);
    let detail = vec![
        ("type", text(kind)),
        ("loc", Value::Array(loc)),
        ("msg", text(msg)),
    ];
    let detail = Value::Array(vec![pairs(detail)]);
    Reply::json(422, pairs(vec![("detail", detail)]))
}

fn body_of(at: &At<'_>) -> Object {
    let body = match at.body() {
        // a long one is recorded as its bytes
        Value::Object(map) if map.contains_key("base64") || map.contains_key("parts") => {
            let options = Options {
                max_depth: 8,
                keep_decimals: false,
            };
            let bytes = at.bytes().ok(); // weakened: then nothing was sent, and the step differs
            let said = bytes.and_then(|bytes| String::from_utf8(bytes).ok()); // weakened: as above
            let read = said.and_then(|said| pycompat::json::read(&said, &options).ok()); // weakened: as above
            read.map_or(Value::Null, |read| read.value)
        }
        body => body,
    };
    match body {
        Value::Object(map) => map,
        _ => Object::new(),
    }
}

/// A list of whole numbers, as the route takes one
fn numbers(body: &Object, key: &str) -> Result<Option<Vec<i64>>, Reply> {
    let Some(Value::Array(items)) = body.get(key) else {
        return Ok(None);
    };
    if items.len() > doses::SEEN_MOST {
        let msg = format!(
            "List should have at most 1000 items after validation, not {}",
            items.len()
        );
        return Err(unprocessable("too_long", vec![text(key)], &msg));
    }
    let mut out = Vec::new();
    for (i, item) in (0..).zip(items) {
        let Value::Int(Int::Small(n)) = item else {
            let msg = "Input should be a valid integer";
            return Err(unprocessable("int_type", vec![text(key), int(i)], msg));
        };
        out.push(*n);
    }
    Ok(Some(out))
}

/// The dose the route makes of a body
fn sent(body: &Object) -> Result<Sent, Reply> {
    let said = |key: &str| match body.get(key) {
        Some(Value::Str(said)) => Some(said.clone()),
        _ => None,
    };
    let amount = match body.get("amount") {
        Some(Value::Int(Int::Small(n))) => n.to_string().parse().ok(), // weakened: every one is a number
        Some(Value::Float(n)) => Some(*n),
        Some(Value::Bool(yes)) => Some(f64::from(u8::from(*yes))),
        Some(Value::Str(n)) => match n.parse() {
            Ok(n) => Some(n),
            Err(_) => {
                let msg = "Input should be a valid number, unable to parse string as a number";
                return Err(unprocessable("float_parsing", vec![text("amount")], msg));
            }
        },
        _ => None,
    };
    Ok(Sent {
        med: said("med").unwrap_or_default(),
        t: said("t").unwrap_or_default(),
        status: said("status").unwrap_or_default(),
        note: said("note"),
        slot: said("slot"),
        amount,
        unit: said("unit"),
        asneeded: body.get("asneeded") == Some(&Value::Bool(true)),
        day: said("day"),
        seen: numbers(body, "seen")?,
        seen_phone: numbers(body, "seen_phone")?,
        was: said("was"),
    })
}

/// The route's answer to a body it doesn't take, where who asks is signed in: that is asked first
fn refused(at: &At<'_>, reply: Reply) -> Result<Reply, ActionError> {
    at.desk.store().read(|r| (at.call.still)(r))?;
    Ok(reply)
}

fn answered<T>(
    at: &At<'_>,
    status: i64,
    done: &Done<T>,
    answer: Vec<(&str, Value)>,
) -> Result<Reply, ActionError> {
    let created = at.desk.store().read(|r| {
        let row = profiles::get(r, at.profile)?;
        Ok::<_, StoreError>(row.map_or(0, |row| row.created))
    })?;
    let mut reply = Reply::json(status, pairs(answer));
    let rev = done.rev.map_or(0, |rev| rev.0);
    let rev = format!("{rev}.{created}");
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

fn number(at: &At<'_>) -> Result<i64, ActionError> {
    let id = at.parts.first().and_then(|id| id.parse().ok()); // weakened: the step then fails
    id.ok_or_else(|| Said::new(Kind::Failed, "no number").into())
}

fn list(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let listed = doses::list(at.desk, &at.call, at.profile)?;
    let listed = listed.iter().map(|dose| Value::Object(dose.write()));
    Ok(Reply::json(
        200,
        pairs(vec![("doses", Value::Array(listed.collect()))]),
    ))
}

fn log(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = match sent(&body_of(at)) {
        Ok(sent) => sent,
        Err(reply) => return refused(at, reply),
    };
    let done = doses::log(at.desk, &at.call, at.profile, &sent)?;
    let dose = Value::Object(done.value.dose.write());
    let answer = vec![
        ("id", int(done.value.id)),
        ("doses", Value::Array(vec![dose])),
    ];
    answered(at, 201, &done, answer)
}

fn change(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = match sent(&body_of(at)) {
        Ok(sent) => sent,
        Err(reply) => return refused(at, reply),
    };
    let done = doses::change(at.desk, &at.call, at.profile, number(at)?, &sent)?;
    let dose = Value::Object(done.value.write());
    let answer = vec![
        ("ok", Value::Bool(true)),
        ("doses", Value::Array(vec![dose])),
    ];
    answered(at, 200, &done, answer)
}

fn remove(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let id = number(at)?;
    let done = doses::remove(at.desk, &at.call, at.profile, id)?;
    let answer = vec![
        ("ok", Value::Bool(true)),
        ("removed", Value::Array(vec![int(id)])),
    ];
    answered(at, 200, &done, answer)
}
