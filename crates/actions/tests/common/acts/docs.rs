//! The recorded requests of the area `docs`

use std::io::Read as _;
use std::sync::Arc;

use actions::docs::{DocId, catalogue, links, tags, views};
use actions::settings::{self, Was, Whose};
use actions::{ActionError, Kind, Said};
use pycompat::json::{Int, Object, Value};
use records::snapshot::ctx::Attached;
use store::raw::{self, Cell, Change};
use store::rows::people::{Role, profiles};
use vault::lookup::SourceKeys;

use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    // a document added, deleted or read again
    ("POST documents/add", "documents added"),
    ("DELETE documents/{}", "documents deleted"),
    (
        "POST documents/{}/read-results",
        "reading a stored document",
    ),
    (
        "do the imported letter's fingerprint is read",
        "documents added",
    ),
    ("do limit CHECK_SECONDS=0", "documents added"),
    ("do limit CHECK_SECONDS=120", "documents added"),
    ("do limit UPLOAD_MAX_FILE_MB=0", "documents added"),
    ("do limit UPLOAD_MAX_FILES=1", "documents added"),
    ("do limits as they were", "documents added"),
    (
        "do clock past the Add's time while a PDF is counted",
        "documents added",
    ),
    ("do an import reads the upload", "documents added"),
    // document rules
    ("GET doc-rules", "document rules"),
    ("POST doc-rules", "document rules"),
    ("PUT doc-rules/{}", "document rules"),
    ("DELETE doc-rules/{}", "document rules"),
    ("POST doc-rules/{}/apply", "document rules"),
    ("POST doc-rules/{}/undo", "document rules"),
    ("do rules", "document rules"),
    ("do words", "words read from a document"),
    ("do a document's text is read", "words read from a document"),
    (
        "do the added document's text is read",
        "words read from a document",
    ),
    // other areas' actions
    ("POST uploads", "uploads"),
    ("PUT uploads/{}/files", "uploads"),
    ("POST uploads/{}/finish", "uploads"),
    ("POST imports/{}/undo", "undo"),
    ("POST manual", "typed records"),
    ("POST edits", "corrections"),
    ("POST costs/bills", "costs"),
    ("POST appeals", "appeals"),
    ("POST followups", "follow-ups"),
    ("DELETE followups/{}", "follow-ups"),
    ("POST journal", "the journal"),
    ("GET emergency", "the emergency card"),
    ("POST /api/profiles", "profiles"),
    ("PUT members", "members"),
    ("POST /api/me/notify/topic", "notifications"),
    ("PUT /api/me/notify", "notifications"),
    ("do put notify.url", "notifications"),
    // rows and files as they stand after changes made elsewhere
    (
        "do link linked of FLTgZDmHDHvaqXDH6UA_9A to event 1",
        "a row of an earlier version",
    ),
    (
        "do link unlinked of FLTgZDmHDHvaqXDH6UA_9A to followup 1",
        "a row of an earlier version",
    ),
    ("do a change to a medication of the records", "medications"),
    (
        "do a document's file is gone from the folder",
        "a file gone from the folder",
    ),
];

const DOES: &[(&str, Does)] = &[
    ("GET documents", list),
    ("PUT documents/{}/details", details),
    ("POST documents/bulk", bulk),
    ("POST documents/{}/links", link),
    ("DELETE documents/{}/links/{}", unlink),
    ("GET doc-tags", tags_listed),
    ("POST doc-tags", make_tag),
    ("PUT doc-tags/{}", change_tag),
    ("DELETE doc-tags/{}", delete_tag),
    ("POST doc-tags/{}/restore", restore_tag),
    ("GET doc-zip", zip),
    ("PUT doc-views", put_views),
    ("PUT keydocs", mark),
    ("DELETE keydocs/{}", unmark),
    ("PUT settings/keyDocs", put_marks),
    ("do text can be read", text_read),
    ("do documents *", many),
    ("do key documents *", many_keys),
    ("do links *", many_links),
];

/// Refused by the shape of what was sent, before anything is asked
const SHAPE: &str = "the shape of what was sent";
const ROUTES: &[(&str, &str)] = &[
    ("acts/docs-bulk step 35", SHAPE),
    ("acts/docs-bulk step 36", SHAPE),
    ("acts/docs-bulk step 37", SHAPE),
    ("acts/docs-emptied step 6", SHAPE),
    ("acts/docs-emptied step 7", SHAPE),
    ("acts/docs-emptied step 8", SHAPE),
    ("acts/docs-emptied step 9", SHAPE),
    ("acts/docs-emptied step 10", SHAPE),
    ("acts/docs-keys step 17", SHAPE),
    ("acts/docs-keys step 18", SHAPE),
    ("acts/docs-links step 32", SHAPE),
    ("acts/docs-links step 33", SHAPE),
    ("acts/docs-tags step 28", SHAPE),
    ("acts/docs-tags step 29", SHAPE),
    ("acts/docs-tags step 30", SHAPE),
    ("acts/docs-tags step 31", SHAPE),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        routes: ROUTES,
        own_brief: &[("GET documents", "the first of them and how many there are")],
        // what is sent as it stands is JSON all the same
        reads: &[("PUT doc-views", "headers")],
        ..Area::new(|| Arc::new(Refusing))
    }
}

// ------------------------------------------------------------ what every route does

fn failed(what: &'static str) -> ActionError {
    Said::new(Kind::Failed, what).into()
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn count(n: usize) -> Value {
    int(i64::try_from(n).unwrap_or(i64::MAX))
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Object {
    pairs.into_iter().collect()
}

fn objects(list: Vec<Object>) -> Value {
    Value::Array(list.into_iter().map(Value::Object).collect())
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

fn number(body: &Object, key: &str) -> Option<i64> {
    match body.get(key) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        // the route reads a number out of a text
        Some(Value::Str(said)) => said.parse().ok(), // weakened: none is no number
        _ => None,
    }
}

fn part(at: &At<'_>, place: usize) -> String {
    at.parts.get(place).cloned().unwrap_or_default()
}

fn doc(at: &At<'_>) -> DocId {
    DocId(part(at, 0))
}

/// The number in the path; one past a row's is none's
fn id(at: &At<'_>) -> i64 {
    part(at, 0).parse().unwrap_or_default()
}

/// The records' revision as the server says it, by who may see the profile
fn rev(at: &At<'_>) -> Result<String, ActionError> {
    let row = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        Ok(profiles::get(r, at.profile)?)
    })?;
    let row = row.ok_or_else(|| failed("no profile"))?;
    Ok(format!("{}.{}", row.records_rev, row.created))
}

/// The answer of a change with the records as the page loads them
fn with_records(at: &At<'_>, status: i64, mut answer: Object) -> Result<Reply, ActionError> {
    let records = match at.desk.records(&at.call, at.profile)? {
        Some(records) => {
            let page = std::str::from_utf8(records.page()).map_err(|_| failed("a page"))?;
            crate::common::held::parsed(page).map_err(|_| failed("a page"))?
        }
        None => Value::Null,
    };
    answer.insert("records", records);
    let mut reply = Reply::json(status, Value::Object(answer));
    reply.headers.push(("x-records-rev", Some(rev(at)?)));
    Ok(reply)
}

// ------------------------------------------------------------ documents

fn list(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let reads = at.kept.values.contains_key("text can be read");
    let listed = catalogue::list(at.desk, &at.call, at.profile, reads)?;
    let rev = rev(at)?;
    Ok(Reply::json(
        200,
        Value::Object(object([
            ("rev", Value::Str(rev)),
            ("docs", objects(listed.docs)),
        ])),
    ))
}

fn text_read(at: &mut At<'_>) -> Result<Reply, ActionError> {
    at.kept
        .values
        .insert("text can be read".to_owned(), Value::Bool(true));
    Ok(Reply::json(200, Value::Null))
}

fn details(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (mut body, doc) = (sent(at), doc(at));
    let was = match body.remove("was") {
        Some(Value::Object(was)) => was,
        _ => Object::new(),
    };
    let done = catalogue::details(at.desk, &at.call, at.profile, &doc, &body, &was)?;
    let mut answer = object([("doc", text(&doc.0))]);
    if let Some(undo) = done.value {
        answer.insert("undo", Value::Str(undo.0));
    }
    with_records(at, 200, answer)
}

fn bulk(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let mut body = sent(at);
    let docs: Vec<DocId> = match body.remove("docs") {
        Some(Value::Array(docs)) => docs
            .into_iter()
            .filter_map(|doc| match doc {
                Value::Str(doc) => Some(DocId(doc)),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    if body.contains_key("undo") {
        at.desk
            .see(&at.call, at.profile, Role::Editor, |_| Ok(()))?;
        if !docs.is_empty() || body.len() > 1 {
            return Err(Said::new(Kind::Wrong, "There's nothing to change.").into());
        }
        let token = word(&body, "undo").unwrap_or_default();
        let undone = catalogue::undo(at.desk, &at.call, at.profile, token)?.value;
        let answer = object([
            ("restored", count(undone.restored)),
            ("kept", count(undone.kept)),
        ]);
        return with_records(at, 200, answer);
    }
    let done = catalogue::bulk(at.desk, &at.call, at.profile, &docs, &body)?.value;
    let missing = done.missing.iter().map(|doc| text(&doc.0)).collect();
    let answer = object([
        ("changed", count(done.changed)),
        ("missing", Value::Array(missing)),
        (
            "undo",
            done.undo.map_or(Value::Null, |undo| Value::Str(undo.0)),
        ),
    ]);
    with_records(at, 200, answer)
}

/// A zip's entries as a recording holds them: each name, what is in it, its mode and its time
fn zip(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let docs = at.query("docs").unwrap_or_default();
    let docs: Vec<DocId> = docs
        .split(',')
        .filter(|doc| !doc.is_empty())
        .map(|doc| DocId(doc.to_owned()))
        .collect();
    let zip = catalogue::zip(at.desk, &at.call, at.profile, &docs)?.value;
    let now = at.call.now;
    let time = format!(
        "{}T{:02}:{:02}:{:02}",
        now.date.isoformat(),
        now.hour,
        now.minute,
        now.second
    );
    let mut entries = Vec::new();
    at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        let files = at.desk.files(r, at.profile)?;
        for file in &zip.files {
            let mut bytes = Vec::new();
            let mut from = files.open(&file.file).map_err(|_| failed("a file"))?;
            from.read_to_end(&mut bytes).map_err(|_| failed("a file"))?;
            let held = match String::from_utf8(bytes) {
                Ok(said) => Value::Str(said),
                Err(bytes) => mark_of(bytes.as_bytes()),
            };
            let entry = vec![text(&file.name), held, text("0600"), text(&time)];
            entries.push(Value::Array(entry));
        }
        Ok(())
    })?;
    let answer = Value::Object(object([("entries", Value::Array(entries))]));
    let mut reply = Reply::json(200, answer);
    reply
        .headers
        .push(("content-disposition", Some(zip.disposition())));
    reply
        .headers
        .push(("content-type", Some("application/zip".to_owned())));
    Ok(reply)
}

/// Bytes that are no text, as a recording marks them
fn mark_of(bytes: &[u8]) -> Value {
    use sha2::Digest as _;
    let hash: String = sha2::Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let mark = Value::Array(vec![count(bytes.len()), Value::Str(hash)]);
    Value::Object(object([("~bytes", mark)]))
}

// ------------------------------------------------------------ links

fn link(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, doc) = (sent(at), doc(at));
    let record = body.get("rec").unwrap_or(&Value::Null);
    links::link(at.desk, &at.call, at.profile, &doc, record)?;
    linked(at, 201, &doc)
}

fn unlink(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (doc, hash) = (doc(at), part(at, 1));
    links::unlink(at.desk, &at.call, at.profile, &doc, &hash)?;
    linked(at, 200, &doc)
}

fn linked(at: &At<'_>, status: i64, doc: &DocId) -> Result<Reply, ActionError> {
    let links = links::of(at.desk, &at.call, at.profile, doc)?;
    with_records(at, status, object([("links", objects(links))]))
}

// ------------------------------------------------------------ tags

fn tags_listed(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let tags = tags::list(at.desk, &at.call, at.profile)?;
    Ok(Reply::json(
        200,
        Value::Object(object([("tags", objects(tags))])),
    ))
}

fn make_tag(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let (name, colour) = (word(&body, "name"), number(&body, "colour"));
    let tag = tags::make(
        at.desk,
        &at.call,
        at.profile,
        name.unwrap_or_default(),
        colour.unwrap_or(-1),
    )?;
    let answer = object([("tag", Value::Object(tag.value.write()))]);
    with_records(at, 201, answer)
}

fn change_tag(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, id) = (sent(at), id(at));
    let (name, colour) = (word(&body, "name"), number(&body, "colour"));
    let tag = tags::change(at.desk, &at.call, at.profile, id, name, colour)?;
    let answer = object([("tag", Value::Object(tag.value.write()))]);
    with_records(at, 200, answer)
}

fn delete_tag(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let undo = tags::delete(at.desk, &at.call, at.profile, id(at))?.value;
    with_records(at, 200, object([("undo", Value::Object(undo.0))]))
}

fn restore_tag(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let undo = match body.get("undo") {
        Some(Value::Object(undo)) => undo.clone(),
        _ => Object::new(),
    };
    let id = part(at, 0);
    let Ok(id) = id.parse() else {
        // a number past a row's: the route's own look at whether the two are the same, and then none's
        let said = undo.get("id").map(pycompat::json::py_str);
        let same = said.as_deref() == Some(&id);
        let kind = if same { Kind::Gone } else { Kind::Wrong };
        return Err(Said::new(kind, "That tag isn't one of this profile's.").into());
    };
    let tag = tags::restore(at.desk, &at.call, at.profile, id, &undo)?;
    let answer = object([("tag", Value::Object(tag.value.write()))]);
    with_records(at, 201, answer)
}

// ------------------------------------------------------------ views and key documents

pub fn put_views(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let mut body = sent(at);
    if body.contains_key("parts") {
        let bytes = at.bytes().map_err(|_| failed("what was sent"))?;
        let said = String::from_utf8(bytes).map_err(|_| failed("what was sent"))?;
        body = match crate::common::held::parsed(&said) {
            Ok(Value::Object(body)) => body,
            _ => return Err(failed("what was sent")),
        };
    }
    let value = body.get("value").unwrap_or(&Value::Null);
    let views = views::save(at.desk, &at.call, at.profile, value, body.get("was"))?;
    Ok(Reply::json(
        200,
        Value::Object(object([("views", Value::Array(views.value))])),
    ))
}

fn mark(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let event = number(&body, "event").unwrap_or_default();
    let (kind, kept) = (word(&body, "kind"), word(&body, "kept"));
    catalogue::mark(
        at.desk,
        &at.call,
        at.profile,
        event,
        kind.unwrap_or_default(),
        kept.unwrap_or_default(),
    )?;
    with_records(at, 200, object([("event", int(event))]))
}

fn unmark(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let event = id(at);
    catalogue::unmark(at.desk, &at.call, at.profile, event)?;
    with_records(at, 200, object([("event", int(event))]))
}

fn put_marks(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let value = body.get("value").unwrap_or(&Value::Null);
    let whose = Whose::Profile(at.profile);
    settings::set(at.desk, &at.call, whose, "keyDocs", value, Was::default())?;
    Err(failed("no recorded step saves marks here"))
}

// ------------------------------------------------------------ rows a case puts in many at a time

fn change(at: &At<'_>, changes: &[Change]) -> Result<Reply, ActionError> {
    raw::change(at.desk.store(), changes)?;
    Ok(Reply::json(200, Value::Null))
}

fn sealed(at: &At<'_>, value: &str) -> Result<Cell, ActionError> {
    let key = at.desk.store().keys().current();
    let sealed = vault::seal::seal_field(key, value).map_err(|_| failed("a seal"))?;
    Ok(Cell::Text(sealed))
}

fn insert<const N: usize>(table: &str, cells: [(&str, Cell); N]) -> Change {
    Change::Insert {
        table: table.to_owned(),
        cells: cells.map(|(name, cell)| (name.to_owned(), cell)).into(),
    }
}

fn now(at: &At<'_>) -> Result<Cell, ActionError> {
    let utc = at.call.now.to_utc().ok_or_else(|| failed("a time"))?;
    Ok(Cell::Int(
        (utc.date.ordinal() - 719_163) * 86_400
            + i64::from(utc.hour) * 3600
            + i64::from(utc.minute) * 60
            + i64::from(utc.second),
    ))
}

fn hashes(at: &At<'_>) -> SourceKeys {
    SourceKeys::from(at.desk.ctx(&at.call).pepper)
}

/// How many the step says
fn many_of(at: &At<'_>) -> Result<i64, ActionError> {
    let said = part(at, 0);
    let first = said.split(' ').next().unwrap_or_default();
    first.parse().map_err(|_| failed("how many"))
}

fn cell(s: &str) -> Cell {
    Cell::Text(s.to_owned())
}

/// `documents N`: an import of N records, each with its document
fn many(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let keys = hashes(at);
    let import = [
        ("id", Cell::Int(2)),
        ("profile_id", Cell::Int(1)),
        ("at", now(at)?),
        ("origin", cell("upload")),
        ("format", cell("fhir")),
        ("meta", sealed(at, "{}")?),
    ];
    let mut changes = vec![insert("imports", import)];
    for n in 1..=many_of(at)? {
        let (key, doc) = (format!("made:many:{n}"), format!("many{n:03}"));
        let body =
            format!(r#"{{"k":"document","t":"2026-08-01","title":"Made {n}","key":"{key}"}}"#);
        let detail =
            format!(r#"{{"type":"file","url":"/api/profiles/1/documents/{doc}","ext":"pdf"}}"#);
        let event = [
            ("profile_id", Cell::Int(1)),
            ("import_id", Cell::Int(2)),
            ("body", sealed(at, &body)?),
            ("detail", sealed(at, &detail)?),
            ("key_hash", Cell::Text(keys.hash(&key))),
        ];
        let document = [
            ("id", cell(&doc)),
            ("profile_id", Cell::Int(1)),
            ("path", sealed(at, &doc)?),
            ("ext", cell("pdf")),
            ("import_id", Cell::Int(2)),
        ];
        changes.extend([insert("events", event), insert("documents", document)]);
    }
    changes.push(Change::Update {
        table: "profiles".to_owned(),
        key: vec![("id".to_owned(), Cell::Int(1))],
        cells: vec![("records_rev".to_owned(), Cell::Int(2))],
    });
    change(at, &changes)
}

/// `key documents N`: with the one there is already, one more than N rows of a key document's
fn many_keys(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let keys = hashes(at);
    let mut changes = Vec::new();
    for n in 0..=many_of(at)? {
        let key = format!("made:key:{n}");
        let row = [
            ("profile_id", Cell::Int(1)),
            ("key_hash", Cell::Text(keys.hash(&key))),
            ("key", sealed(at, &key)?),
            ("body", sealed(at, r#"{"kind":"key","keyKind":"other"}"#)?),
            ("created", now(at)?),
        ];
        changes.push(insert("doc_catalog", row));
    }
    change(at, &changes)
}

/// `links N of DOC`, and `links to N in the profile`
fn many_links(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let keys = hashes(at);
    let said = part(at, 0);
    let row = |doc: String, rec: String, body: Cell| -> Result<Change, ActionError> {
        let row = [
            ("profile_id", Cell::Int(1)),
            ("doc_hash", Cell::Text(doc)),
            ("rec_hash", Cell::Text(rec)),
            ("body", body),
            ("state", cell("linked")),
            ("created", now(at)?),
        ];
        Ok(insert("doc_links", row))
    };
    let mut changes = Vec::new();
    if let Some(most) = said.strip_prefix("to ") {
        let most = most.split(' ').next().unwrap_or_default();
        let most: usize = most.parse().map_err(|_| failed("how many"))?;
        let tables = raw::read(at.desk.store())?;
        let held = tables.iter().find(|(name, _)| name == "doc_links");
        let held = held.map_or(0, |(_, rows)| rows.len());
        let body = r#"{"doc":"made:gone","rec":{"type":"bill","id":10000}}"#;
        let body = sealed(at, body)?;
        for i in 0..most.saturating_sub(held) {
            let (doc, rec) = (format!("{:032x}", i / 100), format!("{i:032x}"));
            changes.push(row(doc, rec, body.clone())?);
        }
        return change(at, &changes);
    }
    let key = "made:fhir:letter.pdf";
    for i in 0..many_of(at)? {
        let id = 1000 + i;
        let reference = format!(r#"{{"id":{id},"type":"followup"}}"#);
        let body = format!(r#"{{"doc":"{key}","rec":{{"type":"followup","id":{id}}}}}"#);
        let body = sealed(at, &body)?;
        changes.push(row(keys.hash(key), keys.hash(&reference), body)?);
    }
    change(at, &changes)
}
