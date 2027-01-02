//! The recorded requests of the area `fixes`

use std::sync::Arc;

use actions::fixes::{self, Alike, Made, ResultDay};
use actions::labs::names::{self, Matched};
use actions::labs::{same, units};
use actions::{ActionError, Call, Desk, Done, Kind, Said};
use pycompat::json::{Int, Object, Value};
use records::Edition;
use store::rows::ProfileId;
use store::rows::people::{Role, profiles};
use store::rows::records::edits;
use store::sealed::Kept;

use crate::common::held::parsed;
use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

const WAITING: &str = "Waiting for you";
const IMPORTS: &str = "an import's review";
const SET: &str = "a person's setting";

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    ("GET look", WAITING),
    ("POST look/marks", WAITING),
    ("DELETE look/marks/{}", WAITING),
    ("POST look/dates", WAITING),
    ("GET labmaps", "the page that lists the matches, a read"),
    ("POST uploads", IMPORTS),
    ("PUT uploads/{}/files", IMPORTS),
    ("POST uploads/{}/finish", IMPORTS),
    ("POST uploads/{}/import", IMPORTS),
    ("POST jobs/{}/reread", IMPORTS),
    ("POST jobs/{}/confirm", IMPORTS),
    ("do jobs", IMPORTS),
    ("do more results of that day arrive", IMPORTS),
    ("do the admin is a viewer of the profile", "members"),
    ("do the editor's person.birthDate is 1990-01-01", SET),
    ("do the editor's dates.timeZone is America/{}", SET),
];

const DOES: &[(&str, Does)] = &[
    ("POST edits", correct),
    ("POST edits/result-day", move_result),
    ("DELETE edits/{}", take_back),
    ("GET edits", list),
    ("GET edits/similar", similar),
    ("POST labmaps", add),
    ("PATCH labmaps/{}", change),
    ("DELETE labmaps/{}", remove),
    ("POST labmaps/undo/{}", undo),
    ("PATCH /api/labmaps/{}", change_every),
    ("DELETE /api/labmaps/{}", remove_every),
    ("POST /api/labmaps/undo/{}", undo_every),
    ("POST same", decide),
    ("DELETE same/{}", undecide),
    ("POST look/units", choose),
    ("DELETE look/units/{}", unchoose),
];

const SHAPE: &str = "the route refuses a field that isn't its type or is too long";

const ROUTES: &[(&str, &str)] = &[
    ("acts/shapes step 1", SHAPE),
    ("acts/shapes step 2", SHAPE),
    ("acts/shapes step 3", SHAPE),
    ("acts/shapes step 4", SHAPE),
    ("acts/shapes step 5", SHAPE),
    ("acts/shapes step 6", SHAPE),
    ("acts/shapes step 8", SHAPE),
    ("acts/shapes step 10", SHAPE),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        routes: ROUTES,
        // what the body sent as bytes is
        reads: &[("POST edits", "headers")],
        ..Area::new(|| Arc::new(Refusing))
    }
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn failed() -> ActionError {
    Said::new(Kind::Failed, "the step isn't as its request is").into()
}

fn sent(at: &At<'_>) -> Object {
    match at.body() {
        Value::Object(body) => body,
        _ => Object::new(),
    }
}

fn word<'a>(body: &'a Object, key: &str) -> Option<&'a str> {
    match body.get(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    }
}

/// A whole number as the route takes one: one written as a text, or as yes or no, too
fn number(body: &Object, key: &str) -> Option<i64> {
    match body.get(key)? {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Bool(said) => Some(i64::from(*said)),
        Value::Str(said) => said.parse().ok(), // weakened: the step then differs
        _ => None,
    }
}

fn numbers(body: &Object, key: &str) -> Vec<i64> {
    let all = match body.get(key) {
        Some(Value::Array(all)) => all.as_slice(),
        _ => &[],
    };
    let whole = all.iter().filter_map(|one| match one {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    });
    whole.collect()
}

fn flag(body: &Object, key: &str, unsaid: bool) -> bool {
    match body.get(key) {
        Some(Value::Bool(said)) => *said,
        _ => unsaid,
    }
}

fn id_of(at: &At<'_>) -> Result<i64, ActionError> {
    let part = at.parts.first().ok_or_else(failed)?;
    part.parse().map_err(|_| failed())
}

/// The profile an admin's change is made from, where the path names one
fn from(at: &At<'_>) -> Option<ProfileId> {
    let id = at.query("profile")?;
    id.parse().ok().map(ProfileId) // weakened: the step then differs
}

/// The answer with the records as the page loads them, and their revision
fn with_records<T>(
    at: &At<'_>,
    status: i64,
    done: &Done<T>,
    mut answer: Object,
) -> Result<Reply, ActionError> {
    let records = at.desk.records(&at.call, at.profile)?.ok_or_else(failed)?;
    let page = std::str::from_utf8(records.page()).map_err(|_| failed())?;
    answer.insert("records", parsed(page).map_err(|_| failed())?);
    let row = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        Ok(profiles::get(r, at.profile)?)
    })?;
    let (rev, row) = done.rev.zip(row).ok_or_else(failed)?;
    let mut reply = Reply::json(status, Value::Object(answer));
    let rev = format!("{}.{}", rev.0, row.created);
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

/// The answer, with the records where the request asks for them
fn asked<T>(at: &At<'_>, done: &Done<T>, answer: Object) -> Result<Reply, ActionError> {
    match at.query("records") {
        Some(_) => with_records(at, 200, done, answer),
        None => Ok(Reply::json(200, Value::Object(answer))),
    }
}

/// A change of the matches as its route answers it
pub fn matched(done: &Matched) -> Object {
    let matches = done.matches.iter().map(|id| int(*id)).collect();
    let series = i64::try_from(done.series).unwrap_or(i64::MAX);
    Object::from([
        ("change", int(done.change)),
        ("matches", Value::Array(matches)),
        ("series", int(series)),
        ("results", int(done.results)),
    ])
}

/// What is done to an entry as its request sends it, and as its route answers it
pub fn corrected(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    body: &Object,
) -> Result<Done<Object>, ActionError> {
    let event = number(body, "event").ok_or_else(failed)?;
    let (also, rule) = (numbers(body, "also"), flag(body, "rule", false));
    if d.ctx(c).edition == Edition::Phone && (!also.is_empty() || rule) {
        // no such route there, whatever is done with them
        d.see(c, p, Role::Editor, |_| Ok(()))?;
        return Err(Said::new(Kind::Gone, "Not found.").into());
    }
    let others = Alike { also: &also, rule };
    let said = |key: &str| word(body, key).unwrap_or_default();
    let many = |made: Made| {
        let mut answer = Object::from([("id", int(made.id))]);
        if let Some(ids) = made.ids {
            answer.insert("ids", Value::Array(ids.into_iter().map(int).collect()));
            answer.insert("rule", made.rule.map_or(Value::Null, int));
        }
        answer
    };
    let one = |id: i64| Object::from([("id", int(id))]);
    Ok(match word(body, "action") {
        Some("rename") => answered(fixes::rename(d, c, p, event, said("title"), others)?, many),
        Some("kind") => answered(fixes::kind(d, c, p, event, said("k"), others)?, many),
        Some("hide") => answered(fixes::hide(d, c, p, event)?, one),
        Some("date") => answered(fixes::date(d, c, p, event, said("t"))?, one),
        Some("not_stay") => answered(fixes::not_stay(d, c, p, event)?, one),
        Some("merge") => answered(fixes::merge(d, c, p, event, number(body, "other"))?, one),
        _ => return Err(failed()),
    })
}

fn answered<T>(done: Done<T>, of: impl FnOnce(T) -> Object) -> Done<Object> {
    Done {
        value: of(done.value),
        rev: done.rev,
        changed: done.changed,
        hook_failed: done.hook_failed,
    }
}

/// A result's new day as its request sends it
pub fn result_day(body: &Object) -> ResultDay<'_> {
    ResultDay {
        day: word(body, "day").unwrap_or_default(),
        days: number(body, "days"),
        mins: number(body, "mins"),
        edit: number(body, "edit"),
        import: number(body, "imp"),
        test: word(body, "test"),
        unit: word(body, "unit"),
        t: word(body, "t"),
        value: word(body, "value"),
    }
}

pub fn correct(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = match at.bytes() {
        // one sent as bytes, which says the same
        Ok(bytes) => std::str::from_utf8(&bytes).map(parsed),
        Err(_) => Ok(Ok(at.body())),
    };
    let Ok(Ok(Value::Object(body))) = body else {
        return Err(failed());
    };
    let done = corrected(at.desk, &at.call, at.profile, &body)?;
    // the word its corrections share is in their rows alone
    let id = number(&done.value, "id").ok_or_else(failed)?;
    let batch = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        let value = edits::get(r, at.profile, id)?.and_then(|row| row.value);
        Ok(match value.map(|value| r.open(&value)) {
            Some(Ok(Kept(Value::Object(value)))) => value.get("batch").cloned(),
            _ => None,
        })
    })?;
    if let Some(Value::Str(batch)) = batch {
        at.drawn.push(batch);
    }
    with_records(at, 201, &done, done.value.clone())
}

fn move_result(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let done = fixes::move_result(at.desk, &at.call, at.profile, &result_day(&body))?;
    let id = done.value.map_or(Value::Null, int);
    with_records(at, 201, &done, Object::from([("id", id)]))
}

pub fn take_back(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = fixes::undo(at.desk, &at.call, at.profile, id_of(at)?)?;
    let mut answer = ok();
    answer.insert("n", int(i64::try_from(done.value).map_err(|_| failed())?));
    with_records(at, 200, &done, answer)
}

fn list(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let edits = fixes::listing(at.desk, &at.call, at.profile)?.edits;
    let answer = Object::from([("edits", Value::Array(edits))]);
    Ok(Reply::json(200, Value::Object(answer)))
}

fn similar(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let event = at.query("event").and_then(|event| event.parse().ok()); // weakened: the step then differs
    let event = event.ok_or_else(failed)?;
    let answer = fixes::similar_entries(at.desk, &at.call, at.profile, event)?;
    Ok(Reply::json(200, Value::Object(answer)))
}

fn ok() -> Object {
    Object::from([("ok", Value::Bool(true))])
}

fn add(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let new = names::New {
        name: word(&body, "name").unwrap_or_default(),
        target: word(&body, "target"),
        refile: flag(&body, "move", true),
    };
    let done = names::add(at.desk, &at.call, at.profile, &new)?;
    asked(at, &done, matched(&done.value))
}

fn change(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let to = names::Change {
        target: word(&body, "target"),
        refile: flag(&body, "move", true),
        keep: flag(&body, "keep", false),
    };
    let done = names::change(at.desk, &at.call, at.profile, id_of(at)?, &to)?;
    asked(at, &done, matched(&done.value))
}

fn remove(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = names::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    asked(at, &done, Object::from([("change", int(done.value))]))
}

fn undo(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = names::undo(at.desk, &at.call, at.profile, id_of(at)?)?;
    asked(at, &done, ok())
}

fn change_every(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let (target, keep) = (word(&body, "target"), flag(&body, "keep", false));
    let (id, from) = (id_of(at)?, from(at));
    let done = names::change_every(at.desk, &at.call, from, id, target, keep)?.value;
    let mut answer = done.shown;
    // no importer has the recorded one's name, which is then its label
    let label = answer.get("importer").cloned().unwrap_or(Value::Null);
    answer.insert("label", label);
    if let Some(change) = done.change {
        answer.insert("change", int(change));
    }
    Ok(Reply::json(200, Value::Object(answer)))
}

fn remove_every(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = names::remove_every(at.desk, &at.call, from(at), id_of(at)?)?;
    let mut answer = ok();
    if let Some(change) = done.value {
        answer.insert("change", int(change));
    }
    Ok(Reply::json(200, Value::Object(answer)))
}

fn undo_every(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let from = from(at).ok_or_else(failed)?;
    names::undo_every(at.desk, &at.call, from, id_of(at)?)?;
    Ok(Reply::json(200, Value::Object(ok())))
}

fn decide(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let reference = word(&body, "ref").unwrap_or_default();
    let is = flag(&body, "same", true);
    let done = same::decide(at.desk, &at.call, at.profile, reference, is)?;
    with_records(at, 201, &done, Object::from([("id", int(done.value))]))
}

fn undecide(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = same::undo(at.desk, &at.call, at.profile, id_of(at)?)?;
    with_records(at, 200, &done, ok())
}

/// A choice as its request sends it, and as its route answers it
pub fn chosen(body: &Object) -> units::Chosen<'_> {
    match word(body, "choice") {
        Some("alias") => units::Chosen::Alias,
        Some("other") => units::Chosen::Other(word(body, "target").unwrap_or_default()),
        _ => units::Chosen::Apart,
    }
}

pub fn made(done: units::Made, body: &Object) -> Object {
    let mut answer = match done {
        units::Made::Kept(id) => Object::from([("id", int(id))]),
        units::Made::Matched { change, results } => {
            Object::from([("change", int(change)), ("results", int(results))])
        }
    };
    answer.insert("choice", text(word(body, "choice").unwrap_or_default()));
    answer
}

fn choose(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let reference = word(&body, "ref").unwrap_or_default();
    let done = units::choose(at.desk, &at.call, at.profile, reference, chosen(&body))?;
    Ok(Reply::json(201, Value::Object(made(done.value, &body))))
}

fn unchoose(at: &mut At<'_>) -> Result<Reply, ActionError> {
    units::undo(at.desk, &at.call, at.profile, id_of(at)?)?;
    Ok(Reply::json(200, Value::Object(ok())))
}
