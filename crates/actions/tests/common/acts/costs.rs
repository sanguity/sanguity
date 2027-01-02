//! The recorded requests of the area `own` that are about costs, appeals and insurance cards

use std::ops::ControlFlow;
use std::sync::Arc;
use std::time::Duration;

use actions::costs::{appeals, insurance, marks, plans};
use actions::done::{JobId, Rev};
use actions::{ActionError, Done, Given, Helper, Kind, Said};
use pycompat::json::{Int, Object, Value};
use records::import::Scan;
use records::wall::{Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use store::rows::entries::insurance_plans;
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

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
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

/// The answer with the cards as they are listed
fn with_plans(at: &mut At<'_>, status: i64, mut answer: Object) -> Result<Reply, ActionError> {
    let plans = insurance::listing(at.desk, &at.call, at.profile)?;
    let plans = plans.plans.into_iter().map(Value::Object).collect();
    answer.insert("plans", Value::Array(plans));
    Ok(Reply::json(status, Value::Object(answer)))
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

// ------------------------------------------------------------ appeals

/// The documents a removal named, sent back
pub fn links(sent: &Object) -> Vec<String> {
    let Some(Value::Array(links)) = sent.get("links") else {
        return Vec::new();
    };
    let doc = |link: &Value| match link {
        Value::Object(link) => word(link, "doc").map(str::to_owned),
        _ => None,
    };
    links.iter().filter_map(doc).collect()
}

/// A new appeal as a request sends it, with the documents it was linked to
pub fn new_appeal<'a>(sent: &Object, links: &'a [String]) -> appeals::New<'a> {
    let mut fields = sent.clone();
    for key in ["claim", "bill", "links", "again", "show", "was"] {
        fields.remove(key);
    }
    appeals::New {
        fields,
        claim: whole(sent, "claim"),
        bill: whole(sent, "bill"),
        links,
        again: whole(sent, "again"),
        show: sent.get("show") == Some(&Value::Bool(true)),
    }
}

/// What a removal answers of what was removed
pub fn removed(gone: &appeals::Removed) -> Object {
    let mut was = gone.was.clone();
    if gone.show {
        was.insert("show", Value::Bool(true));
    }
    let doc = |doc: &String| Value::Object([("doc", text(doc))].into());
    let links = gone.links.iter().map(doc).collect();
    [
        ("removed", Value::Object(was)),
        ("links", Value::Array(links)),
    ]
    .into()
}

fn add_appeal(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let sent = body(at)?;
    let links = links(&sent);
    let new = new_appeal(&sent, &links);
    let done = appeals::add(at.desk, &at.call, at.profile, &new)?;
    with_records(at, 201, &done, [("id", int(done.value))].into())
}

fn change_appeal(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (fields, was) = with_version(body(at)?);
    let (id, was) = (id_of(at)?, was.as_deref());
    let done = appeals::change(at.desk, &at.call, at.profile, id, &fields, was)?;
    with_records(at, 200, &done, [("id", int(id))].into())
}

fn remove_appeal(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = appeals::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    with_records(at, 200, &done, removed(&done.value))
}

fn show_appeal(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (sent, id) = (body(at)?, id_of(at)?);
    let show = sent.get("show") == Some(&Value::Bool(true));
    let others = match sent.get("show_others") {
        Some(Value::Bool(others)) => Some(*others),
        _ => None,
    };
    let done = appeals::show(at.desk, &at.call, at.profile, id, show, others)?;
    with_records(at, 200, &done, [("id", int(id))].into())
}

// ------------------------------------------------------------ insurance cards

fn add_card(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = insurance::add(at.desk, &at.call, at.profile, &body(at)?)?;
    with_plans(at, 201, [("id", int(done.value))].into())
}

fn change_card(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (fields, was) = with_version(body(at)?);
    let (id, was) = (id_of(at)?, was.as_deref());
    insurance::change(at.desk, &at.call, at.profile, id, &fields, was)?;
    with_plans(at, 200, [("id", int(id))].into())
}

fn remove_card(at: &mut At<'_>) -> Result<Reply, ActionError> {
    insurance::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    with_plans(at, 200, Object::new())
}

/// What is answered of a photo that was kept
pub fn photo_kept(photo: &insurance::Photo) -> Object {
    let removed = photo.removed.iter().map(|one| text(one)).collect();
    [
        ("type", text(photo.kind)),
        ("bytes", int(i64::try_from(photo.bytes).unwrap_or(-1))),
        ("removed", Value::Array(removed)),
    ]
    .into()
}

fn photo(at: &mut At<'_>, side: insurance::Side) -> Result<Reply, ActionError> {
    let sent = at.bytes().map_err(|_| failed())?;
    let (id, mut from) = (id_of(at)?, sent.as_slice());
    let done = insurance::photo(at.desk, &at.call, at.profile, id, side, &mut from)?;
    // its file's name is drawn at random, and is in no answer
    let row = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        Ok(insurance_plans::get(r, at.profile, id)?)
    })?;
    let names = row.into_iter().flat_map(|row| [row.front, row.back]);
    let names = names.flatten().map(|file| file.replace(".img", ""));
    at.drawn.extend(names);
    with_plans(at, 201, photo_kept(&done.value))
}

fn front(at: &mut At<'_>) -> Result<Reply, ActionError> {
    photo(at, insurance::Side::Front)
}

fn back(at: &mut At<'_>) -> Result<Reply, ActionError> {
    photo(at, insurance::Side::Back)
}

fn front_off(at: &mut At<'_>) -> Result<Reply, ActionError> {
    insurance::photo_off(
        at.desk,
        &at.call,
        at.profile,
        id_of(at)?,
        insurance::Side::Front,
    )?;
    with_plans(at, 200, Object::new())
}

fn back_off(at: &mut At<'_>) -> Result<Reply, ActionError> {
    insurance::photo_off(
        at.desk,
        &at.call,
        at.profile,
        id_of(at)?,
        insurance::Side::Back,
    )?;
    with_plans(at, 200, Object::new())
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
    ("POST appeals", add_appeal),
    ("PUT appeals/{}", change_appeal),
    ("PUT appeals/{}/show", show_appeal),
    ("DELETE appeals/{}", remove_appeal),
    ("POST insurance", add_card),
    ("PUT insurance/{}", change_card),
    ("DELETE insurance/{}", remove_card),
    ("PUT insurance/{}/front", front),
    ("PUT insurance/{}/back", back),
    ("DELETE insurance/{}/front", front_off),
    ("DELETE insurance/{}/back", back_off),
];

const JOURNAL: &str = "the journal";
const FAMILY: &str = "the family's history";
const FOLLOWUPS: &str = "follow-ups";
const REQUESTS: &str = "records requests";

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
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
        reads: &[
            ("POST costs/plans", "headers"),
            ("PUT insurance/{}/front", "headers"),
        ],
        routes: &[("acts/insurance step 38", "a length that is no number")],
        ..Area::new(|| Arc::new(Looking))
    }
}
