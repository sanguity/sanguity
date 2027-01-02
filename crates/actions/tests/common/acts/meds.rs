//! The recorded requests of the area `meds`

use std::sync::Arc;

use actions::done::Rev;
use actions::fixes;
use actions::meds::list;
use actions::{ActionError, Done, Kind, Said};
use pycompat::json::{Int, Object, Value};
use records::meds::list::{MedEntry, entries};
use store::rows::people::{Role, profiles};
use store::rows::records::edits;
use store::rows::versions;
use store::sealed::Kept;

use super::doses;
use crate::common::held::parsed;
use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn failed() -> ActionError {
    Said::new(Kind::Failed, "the step isn't as its request is").into()
}

/// What a request's body holds, each key that isn't given as null
struct Sent(Object);

impl Sent {
    fn of(at: &At<'_>) -> Result<Sent, ActionError> {
        match at.body() {
            Value::Object(body) => Ok(Sent(body)),
            _ => Err(failed()),
        }
    }

    fn text(&self, key: &str) -> Option<&str> {
        match self.0.get(key) {
            Some(Value::Str(text)) => Some(text),
            _ => None,
        }
    }

    fn given(&self, key: &str) -> Option<&Value> {
        self.0.get(key).filter(|value| **value != Value::Null)
    }

    fn whole(&self, key: &str) -> Option<i64> {
        match self.0.get(key) {
            Some(Value::Int(Int::Small(n))) => Some(*n),
            _ => None,
        }
    }

    /// The route's refusal of a field that isn't its type, before any action is asked
    fn unlike(&self, key: &str, kind: &str, is: fn(&Value) -> bool) -> Option<Reply> {
        let (kind, words) = match (self.given(key), kind) {
            (None, "missing") => ("missing", "Field required"),
            (None, _) | (_, "missing") => return None,
            (Some(value), _) if is(value) => return None,
            (_, "string_type") => ("string_type", "Input should be a valid string"),
            (_, "list_type") => ("list_type", "Input should be a valid list"),
            (_, "dict_type") => ("dict_type", "Input should be a valid dictionary"),
            (_, kind) => (
                kind,
                "Input should be a valid boolean, unable to interpret input",
            ),
        };
        let place = Value::Array(vec![text("body"), text(key)]);
        let one = Object::from([("type", text(kind)), ("loc", place), ("msg", text(words))]);
        let detail = Value::Array(vec![Value::Object(one)]);
        Some(Reply::json(422, Value::Object([("detail", detail)].into())))
    }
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
    let (Some(Rev(rev)), Some(row)) = (done.rev, row) else {
        return Err(failed());
    };
    let mut reply = Reply::json(status, Value::Object(answer));
    let rev = format!("{rev}.{}", row.created);
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

fn id_of(at: &At<'_>) -> Result<i64, ActionError> {
    let part = at.parts.first().ok_or_else(failed)?;
    part.parse().map_err(|_| failed())
}

fn add(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    if let Some(reply) = sent.unlike("name", "string_type", |v| matches!(v, Value::Str(_))) {
        return Ok(reply);
    }
    let links = match sent.given("links") {
        Some(Value::Array(links)) => links.as_slice(),
        _ => &[],
    };
    let doc = |one: &Value| match one {
        Value::Object(one) => match one.get("doc") {
            Some(Value::Str(doc)) => Some(doc.clone()),
            _ => None,
        },
        _ => None,
    };
    let links: Vec<String> = links.iter().filter_map(doc).collect();
    let new = list::New {
        fields: sent.0.clone(),
        key: sent.text("key"),
        again: sent.given("again"),
        links: &links,
    };
    let done = list::add(at.desk, &at.call, at.profile, &new)?;
    let drawn = done.value.key.strip_prefix("own:");
    at.drawn.extend(drawn.map(str::to_owned));
    let answer = [("id", int(done.value.id)), ("key", text(&done.value.key))];
    with_records(at, 201, &done, answer.into())
}

fn change(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (sent, id) = (Sent::of(at)?, id_of(at)?);
    let was = version(at, sent.text("was"), |one| one.get("id") == Some(&int(id)))?;
    let was = was.as_deref();
    let done = list::change(at.desk, &at.call, at.profile, id, &sent.0, was)?;
    let answer = [("id", int(done.value.id)), ("key", text(&done.value.key))];
    with_records(at, 200, &done, answer.into())
}

fn remove(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = list::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    let doc = |doc: &String| Value::Object([("doc", text(doc))].into());
    let answer = [
        ("removed", Value::Object(done.value.was.clone())),
        ("key", text(&done.value.key)),
        (
            "links",
            Value::Array(done.value.links.iter().map(doc).collect()),
        ),
    ];
    with_records(at, 200, &done, answer.into())
}

fn change_listed(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    if let Some(reply) = sent.unlike("again", "list_type", |v| matches!(v, Value::Array(_))) {
        return Ok(reply);
    }
    let key = sent.text("key").unwrap_or_default();
    let again = sent.given("again");
    let was = version(at, sent.text("was"), |one| {
        one.get("key") == Some(&text(key))
    })?;
    let was = was.as_deref();
    let done = list::change_listed(at.desk, &at.call, at.profile, key, &sent.0, again, was)?;
    let was = done.value.was.clone();
    let answer = [
        ("id", done.value.id.map_or(Value::Null, int)),
        ("key", text(key)),
        ("was", was.map_or(Value::Null, Value::Object)),
    ];
    with_records(at, 200, &done, answer.into())
}

fn hide(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    if let Some(reply) = sent.unlike("hidden", "bool_parsing", |v| matches!(v, Value::Bool(_))) {
        return Ok(reply);
    }
    let key = sent.text("key").unwrap_or_default();
    let hidden = sent.0.get("hidden") == Some(&Value::Bool(true));
    let done = list::hide(at.desk, &at.call, at.profile, key, hidden)?;
    let id = done.value.id.map_or(Value::Null, int);
    with_records(at, 200, &done, [("id", id), ("key", text(key))].into())
}

fn stop(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    if let Some(reply) = sent.unlike("day", "missing", |_| true) {
        return Ok(reply);
    }
    let key = sent.text("key").unwrap_or_default();
    let stop = list::Stop {
        key,
        day: sent.text("day").unwrap_or_default(),
        reason: sent.text("reason").unwrap_or_default(),
        ahead: match sent.0.get("ahead") {
            Some(Value::Bool(ahead)) => Some(*ahead),
            _ => None,
        },
    };
    let done = list::stop(at.desk, &at.call, at.profile, &stop)?;
    let was = Value::Object(done.value.clone());
    with_records(at, 200, &done, [("key", text(key)), ("was", was)].into())
}

fn start(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    let key = sent.text("key").unwrap_or_default();
    let day = sent.text("day").unwrap_or_default();
    let done = list::start(at.desk, &at.call, at.profile, key, day)?;
    let was = Value::Object(done.value.clone());
    with_records(at, 200, &done, [("key", text(key)), ("was", was)].into())
}

fn put_taking(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    if let Some(reply) = sent.unlike("was", "dict_type", |v| matches!(v, Value::Object(_))) {
        return Ok(reply);
    }
    let Some(Value::Object(was)) = sent.0.get("was") else {
        return Err(failed());
    };
    let key = sent.text("key").unwrap_or_default();
    let done = list::put_taking(at.desk, &at.call, at.profile, key, was)?;
    with_records(at, 200, &done, [("key", text(key))].into())
}

fn correct(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = Sent::of(at)?;
    let event = sent.whole("event").ok_or_else(failed)?;
    let done = match sent.text("action") {
        Some("rename") => {
            let also = match sent.given("also") {
                Some(Value::Array(also)) => also.as_slice(),
                _ => &[],
            };
            let also = also.iter().filter_map(|one| match one {
                Value::Int(Int::Small(id)) => Some(*id),
                _ => None,
            });
            let also: Vec<i64> = also.collect();
            let title = sent.text("title").unwrap_or_default();
            list::rename(at.desk, &at.call, at.profile, event, title, &also)?
        }
        Some("merge") => {
            let other = sent.whole("other");
            let done = fixes::merge(at.desk, &at.call, at.profile, event, other)?;
            let answer = Object::from([("id", int(done.value))]);
            return with_records(at, 201, &done, answer);
        }
        _ => return Err(failed()),
    };
    // the word its corrections share is in their rows alone
    let batch = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        let row = edits::get(r, at.profile, done.value.id)?;
        let value = row.and_then(|row| row.value).map(|value| r.open(&value));
        Ok(match value {
            Some(Ok(Kept(Value::Object(value)))) => value.get("batch").cloned(),
            _ => None,
        })
    })?;
    if let Some(Value::Str(batch)) = batch {
        at.drawn.push(batch);
    }
    let mut answer = Object::from([("id", int(done.value.id))]);
    if let Some(ids) = &done.value.ids {
        let ids = ids.iter().map(|&id| int(id)).collect();
        answer.insert("ids", Value::Array(ids));
        answer.insert("rule", Value::Null);
    }
    with_records(at, 201, &done, answer)
}

fn separate(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = list::separate(at.desk, &at.call, at.profile, id_of(at)?)?;
    let n = i64::try_from(done.value).map_err(|_| failed())?;
    with_records(
        at,
        200,
        &done,
        [("ok", Value::Bool(true)), ("n", int(n))].into(),
    )
}

/// The entries as they are listed now, each with its version
fn entries_now(at: &At<'_>) -> Result<Vec<Object>, ActionError> {
    let opened = at.desk.opened(&at.call, at.profile)?.ok_or_else(failed)?;
    let versions = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        Ok(versions::of_profile(r, at.profile)?)
    })?;
    let rev = |id| {
        versions
            .of("med_entries", id)
            .unwrap_or_default()
            .to_owned()
    };
    let all = entries(&opened.rows.med_entries, &rev)?;
    Ok(all.into_iter().map(|MedEntry(one)| one).collect())
}

/// The list of entries, a read: it gives each one's version, which a change sends back
fn listing(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let all = entries_now(at)?;
    for one in &all {
        if let Some(Value::Str(rev)) = one.get("rev") {
            at.kept.values.insert(rev.clone(), Value::Null);
        }
    }
    let all = all.into_iter().map(Value::Object).collect();
    let answer = [("entries", Value::Array(all))];
    Ok(Reply::json(200, Value::Object(answer.into())))
}

/// The version a change is sent with. One that no list gave was read in an answer's records, which a recording names by
/// their keys alone: it stands for the entry's as it is now
fn version(
    at: &At<'_>,
    was: Option<&str>,
    entry: impl Fn(&Object) -> bool,
) -> Result<Option<String>, ActionError> {
    let Some(was) = was else { return Ok(None) };
    let hex = was.len() == 20 && was.bytes().all(|b| b.is_ascii_hexdigit());
    if hex && !at.kept.values.contains_key(was) {
        let now = entries_now(at)?.into_iter().find(entry);
        if let Some(Value::Str(rev)) = now.and_then(|mut now| now.remove("rev")) {
            return Ok(Some(rev));
        }
    }
    Ok(Some(was.to_owned()))
}

const DOES: &[(&str, Does)] = &[
    ("GET medications/doses", doses::list),
    ("POST medications/doses", doses::log),
    ("PUT medications/doses/{}", doses::change),
    ("DELETE medications/doses/{}", doses::remove),
    ("GET medications/entries", listing),
    ("POST medications/own", add),
    ("PUT medications/own/{}", change),
    ("DELETE medications/own/{}", remove),
    ("PUT medications/listed", change_listed),
    ("PUT medications/hidden", hide),
    ("POST medications/stopped", stop),
    ("POST medications/again", start),
    ("PUT medications/taking", put_taking),
    ("POST edits", correct),
    ("DELETE edits/{}", separate),
];

const SET: &str = "a person's setting";
const CAME: &str = "records that come in";

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    ("GET medications/reminders", "schedules by themselves"),
    ("POST medications/reminders", "schedules by themselves"),
    ("PUT medications/reminders/{}", "schedules by themselves"),
    ("PATCH medications/reminders/{}", "schedules by themselves"),
    ("DELETE medications/reminders/{}", "schedules by themselves"),
    ("PUT medications/supply", "supply by itself"),
    ("POST medications/supply/counts", "supply by itself"),
    ("DELETE medications/supply/counts/{}", "supply by itself"),
    ("do 15 counts of October", "supply by itself"),
    ("POST journal", "the journal"),
    ("POST documents/{}/links", "documents"),
    ("do the phone sends doses", "the phone's own doses"),
    ("do the phone sends a dose", "the phone's own doses"),
    ("do the records' import is undone", "an import's undo"),
    ("do fictionol listed again", CAME),
    ("do more records arrive", CAME),
    ("do a stronger listing arrives, stopped", CAME),
    ("do the editor's dates.format is mdy", SET),
    ("do the editor's dates.format is ymd", SET),
    ("do the editor's dates.format is dmy", SET),
    ("do the editor's dates.timeZone is America/{}", SET),
    ("do the editor's dates.timeZone is Asia/{}", SET),
    ("do the editor's dates.timeZone is Pacific/{}", SET),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        reads: &[("POST medications/doses", "headers")],
        carried: &[(
            "acts/beside step 28",
            "a dose of a medication that is listed no more keeps the name it was logged with",
        )],
        ..Area::new(|| Arc::new(Refusing))
    }
}
