//! The recorded requests of the area `own` that are about costs, appeals and insurance cards

use std::ops::ControlFlow;
use std::sync::Arc;
use std::time::Duration;

use actions::costs::{marks, plans};
use actions::done::{JobId, Rev};
use actions::{ActionError, Done, Given, Helper, Kind, Said};
use pycompat::json::{Int, Object, Value};
use records::import::Scan;
use records::wall::{Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use store::rows::people::{Role, profiles};

use crate::common::held::parsed;
use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

/// A helper that looks at pictures as the real one does, in the test's own process
pub struct Looking;

impl Helper for Looking {
    fn read(
        &self,
        job: &Job,
        files: &[Given],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Refusing.read(job, files, on)
    }

    fn scan(&self, file: Given, ext: &str) -> Result<Scan, WallError> {
        Refusing.scan(file, ext)
    }

    fn unpack(
        &self,
        zip: Given,
        rules: &Unpack,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Refusing.unpack(zip, rules, within, on)
    }

    fn without_cycle(
        &self,
        xml: Given,
        tracking: bool,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Refusing.without_cycle(xml, tracking, within, on)
    }

    fn look(&self, files: &[Given], ask: Look) -> Result<Looked, WallError> {
        let [file] = files else {
            return Err(WallError::Refused);
        };
        let mut all = Vec::new();
        let mut from = file.open().map_err(|_| WallError::Refused)?;
        from.read_to_end(&mut all).map_err(|_| WallError::Refused)?;
        records::wall::look(&all, ask)
    }

    fn stop(&self, job: JobId) -> bool {
        Refusing.stop(job)
    }
}

fn failed() -> ActionError {
    Said::new(Kind::Failed, "the step isn't as its request is").into()
}

/// The JSON sent, which one step gives as its bytes
fn body(at: &At<'_>) -> Result<Object, ActionError> {
    let sent = match at.body() {
        Value::Object(body) if body.contains_key("base64") => {
            let bytes = at.bytes().map_err(|_| failed())?;
            let sent = String::from_utf8(bytes).map_err(|_| failed())?;
            parsed(&sent).map_err(|_| failed())?
        }
        sent => sent,
    };
    match sent {
        Value::Object(sent) => Ok(sent),
        _ => Err(failed()),
    }
}

fn whole(body: &Object, key: &str) -> Option<i64> {
    match body.get(key) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

fn word<'a>(body: &'a Object, key: &str) -> Option<&'a str> {
    match body.get(key) {
        Some(Value::Str(word)) => Some(word),
        _ => None,
    }
}

fn id_of(at: &At<'_>) -> Result<i64, ActionError> {
    let part = at.parts.first().ok_or_else(failed)?;
    part.parse().map_err(|_| failed())
}

/// The version a change is sent with, and the fields without it
fn with_version(mut fields: Object) -> (Object, Option<String>) {
    let was = match fields.remove("was") {
        Some(Value::Str(was)) => Some(was),
        _ => None,
    };
    (fields, was)
}

// ------------------------------------------------------------ what is answered

/// The records' revision as a header says it
fn revision<T>(at: &At<'_>, done: &Done<T>) -> Result<String, ActionError> {
    let row = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        Ok(profiles::get(r, at.profile)?)
    })?;
    match (done.rev, row) {
        (Some(Rev(rev)), Some(row)) => Ok(format!("{rev}.{}", row.created)),
        _ => Err(failed()),
    }
}

fn page(at: &At<'_>) -> Result<Object, ActionError> {
    let records = at.desk.records(&at.call, at.profile)?.ok_or_else(failed)?;
    let page = std::str::from_utf8(records.page()).map_err(|_| failed())?;
    match parsed(page).map_err(|_| failed())? {
        Value::Object(page) => Ok(page),
        _ => Err(failed()),
    }
}

/// The answer with what Costs reads of the records
fn with_costs<T>(
    at: &At<'_>,
    status: i64,
    done: &Done<T>,
    mut answer: Object,
) -> Result<Reply, ActionError> {
    let oop = page(at)?.remove("oop");
    answer.insert("oop", oop.unwrap_or(Value::Null));
    let mut reply = Reply::json(status, Value::Object(answer));
    let rev = revision(at, done)?;
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

/// The answer with the records as the page loads them
fn with_records<T>(
    at: &At<'_>,
    status: i64,
    done: &Done<T>,
    mut answer: Object,
) -> Result<Reply, ActionError> {
    answer.insert("records", Value::Object(page(at)?));
    let mut reply = Reply::json(status, Value::Object(answer));
    let rev = revision(at, done)?;
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

// ------------------------------------------------------------ Costs

/// What a request says of a payment or a claim
pub fn said(body: &Object) -> marks::Mark<'_> {
    marks::Mark {
        payment: word(body, "payment"),
        event: whole(body, "event"),
        hsa: word(body, "hsa").map(|tag| match tag {
            "HSA" => marks::Tag::Hsa,
            "FSA" => marks::Tag::Fsa,
            "none" => marks::Tag::None,
            _ => marks::Tag::Auto,
        }),
        claim: whole(body, "claim"),
        same: body.get("same").and_then(|same| match same {
            Value::Null => None,
            Value::Bool(same) => Some(marks::Same::Is(*same)),
            _ => Some(marks::Same::Auto),
        }),
    }
}

fn mark(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = body(at)?;
    let done = marks::mark(at.desk, &at.call, at.profile, &said(&sent))?;
    let mark = Value::Object(done.value.clone());
    with_costs(at, 200, &done, [("mark", mark)].into())
}

fn add_plan(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = plans::add_plan(at.desk, &at.call, at.profile, &body(at)?)?;
    with_costs(at, 201, &done, Object::new())
}

fn change_plan(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (fields, was) = with_version(body(at)?);
    let (id, was) = (id_of(at)?, was.as_deref());
    let done = plans::change_plan(at.desk, &at.call, at.profile, id, &fields, was)?;
    with_costs(at, 200, &done, Object::new())
}

fn remove_plan(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = plans::remove_plan(at.desk, &at.call, at.profile, id_of(at)?)?;
    with_costs(at, 200, &done, Object::new())
}

pub fn bill(sent: &Object) -> plans::Bill {
    plans::Bill {
        fields: sent.clone(),
        claim: whole(sent, "claim"),
        file_import: whole(sent, "file_import"),
        drop_file: sent.get("drop_file") == Some(&Value::Bool(true)),
    }
}

/// With a file just attached, the records too: its document is new to the page
fn with_bill<T>(
    at: &At<'_>,
    status: i64,
    bill: &plans::Bill,
    done: &Done<T>,
) -> Result<Reply, ActionError> {
    match bill.file_import {
        Some(_) => with_records(at, status, done, Object::new()),
        None => with_costs(at, status, done, Object::new()),
    }
}

fn add_bill(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let bill = bill(&body(at)?);
    let done = plans::add_bill(at.desk, &at.call, at.profile, &bill)?;
    with_bill(at, 201, &bill, &done)
}

fn change_bill(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (sent, was) = with_version(body(at)?);
    let (id, was, bill) = (id_of(at)?, was.as_deref(), bill(&sent));
    let done = plans::change_bill(at.desk, &at.call, at.profile, id, &bill, was)?;
    with_bill(at, 200, &bill, &done)
}

fn remove_bill(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = plans::remove_bill(at.desk, &at.call, at.profile, id_of(at)?)?;
    with_costs(at, 200, &done, Object::new())
}

// ------------------------------------------------------------ the table

const DOES: &[(&str, Does)] = &[
    ("PUT costs/mark", mark),
    ("POST costs/plans", add_plan),
    ("PUT costs/plans/{}", change_plan),
    ("DELETE costs/plans/{}", remove_plan),
    ("POST costs/bills", add_bill),
    ("PUT costs/bills/{}", change_bill),
    ("DELETE costs/bills/{}", remove_bill),
];

const JOURNAL: &str = "the journal";
const FAMILY: &str = "the family's history";
const FOLLOWUPS: &str = "follow-ups";
const REQUESTS: &str = "records requests";

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    ("POST appeals", "appeals"),
    ("PUT appeals/{}", "appeals"),
    ("PUT appeals/{}/show", "appeals"),
    ("DELETE appeals/{}", "appeals"),
    ("POST insurance", "insurance cards"),
    ("PUT insurance/{}", "insurance cards"),
    ("DELETE insurance/{}", "insurance cards"),
    ("PUT insurance/{}/front", "insurance cards"),
    ("PUT insurance/{}/back", "insurance cards"),
    ("DELETE insurance/{}/front", "insurance cards"),
    ("DELETE insurance/{}/back", "insurance cards"),
    ("GET costs/tax-report", "a file that leaves"),
    (
        "GET insurance/{}/front",
        "a photo shown, which writes nothing",
    ),
    ("POST insurance/read", "text recognition"),
    ("POST journal", JOURNAL),
    ("POST journal/group", JOURNAL),
    ("PUT journal/{}", JOURNAL),
    ("DELETE journal/{}", JOURNAL),
    ("GET journal/photos/{}", JOURNAL),
    ("DELETE journal/spots/photos/{}", JOURNAL),
    ("PUT journal/spots/{}", JOURNAL),
    ("POST journal/spots/{}/merge", JOURNAL),
    ("PUT settings/journal.groups", "a profile's setting"),
    ("PUT settings/dates.timeZone", "a person's setting"),
    ("POST family/own", FAMILY),
    ("PUT family/own/{}", FAMILY),
    ("DELETE family/own/{}", FAMILY),
    ("PUT family/hidden", FAMILY),
    ("POST followups", FOLLOWUPS),
    ("PUT followups/{}", FOLLOWUPS),
    ("PATCH followups/{}", FOLLOWUPS),
    ("DELETE followups/{}", FOLLOWUPS),
    ("POST requests", REQUESTS),
    ("PUT requests/{}", REQUESTS),
    ("PUT requests/{}/import", REQUESTS),
    ("DELETE requests/{}", REQUESTS),
    ("POST documents/{}/links", "documents"),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        // what the body is, and how long
        reads: &[("POST costs/plans", "headers")],
        ..Area::new(|| Arc::new(Looking))
    }
}
