//! The medication list: a person's own, and their changes to the records'
//!
//! A person's own medication is an entry with a key of its own, kept for good. A change is found by the key of the
//! records' medication it is of, whose records stay as they are: only what differs from them is kept. Renaming, merging
//! and separating correct the records a medication is made of, as the corrections of any other record do.

use std::collections::BTreeSet;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::text::{casefold, decimal, join_words, strip};
use pycompat::zone::Zone;
use records::assemble::Mode;
use records::base::identity::key_of;
use records::docs::{links as doc_links, list as doc_list};
use records::import::clinical::last_listed;
use records::meds::list::{self as meds, Med, MedEntry, Span, current, in_order, lead};
use records::snapshot::ctx::Settings;
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;
use store::activity::Action;
use store::error::StoreError;
use store::rows::entries::{doc_links as link_rows, med_entries};
use store::rows::people::Role;
use store::rows::records::{edits, events};
use store::rows::{ProfileId, versions};
use store::sealed::{Kept, Sealed};
use store::tx::Write;
use vault::error::VaultError;
use vault::lookup::{Label, SourceKeys, lookup};

use super::follow::{self, Left, Moved};
use crate::call::{By, Call};
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Done, Kind, Said, later};
use crate::gate::{self, CHANGED, Need};

/// An entry's fields, in the order they are kept in, each with the most characters it takes; a day is checked as one
const FIELDS: [(&str, usize); 10] = [
    ("name", 200),
    ("strength", 100),
    ("dose", 500),
    ("route", 100),
    ("start", usize::MAX),
    ("stop", usize::MAX),
    ("status", 40),
    ("prescriber", 200),
    ("note", 2000),
    ("reason", REASON_MOST),
];
const REASON_MOST: usize = 500;
/// What Stopped taking and Started again change, and their undo puts back
const TAKING: [&str; 4] = ["stop", "reason", "status", "again"];
/// The times a medication can have been started again
const AGAIN_MOST: usize = 100;
/// The documents an entry put back is linked to again
const LINKS_MOST: usize = 500;
/// The similar records renamed at once
const SIMILAR_MOST: usize = 2000;
const TITLE_MOST: usize = 300;
const LAST_YEAR: i32 = 2200;
const TABLE: &str = "med_entries";

const NO_MED: &str = "No such medication.";
const NO_OWN: &str = "No such medication of your own.";
const NO_LISTED: &str = "No such medication in the records.";
const NO_EVENT: &str = "There's no such event in this profile's records.";
const NO_EDIT: &str = "No such edit.";

fn refused(kind: Kind, words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    Said::new(kind, words).into()
}

fn wrong(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    refused(Kind::Wrong, words)
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

// ------------------------------------------------------------ what was sent

/// A new medication of the person's own, or one that was removed put back
#[derive(Default)]
pub struct New<'a> {
    /// The form's fields, each a text; one not given, or null, is none
    pub fields: Object,
    /// The one it had, its removal undone
    pub key: Option<&'a str>,
    /// With `key`: the times it was started again
    pub again: Option<&'a Value>,
    /// The documents it was linked to, by their ids
    pub links: &'a [String],
}

/// Stopped taking
pub struct Stop<'a> {
    pub key: &'a str,
    /// YYYY-MM-DD
    pub day: &'a str,
    /// The person's words, or none
    pub reason: &'a str,
    /// Whether the day is still to come where the person is; None: by their time zone
    pub ahead: Option<bool>,
}

/// An entry of the person's own, by its row and its key
#[derive(Debug, PartialEq, Eq)]
pub struct Entry {
    pub id: i64,
    pub key: String,
}

/// An entry removed: what it was, for its undo ([`add`] with the key)
pub struct Removed {
    pub key: String,
    /// Its fields and its key, and the times it was started again
    pub was: Object,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

/// A change to one of the records' medications
pub struct Changed {
    /// The change's row; None where nothing of it is left
    pub id: Option<i64>,
    /// The change as it was, for an undo; None where there was none
    pub was: Option<Object>,
}

/// A correction of a medication's records
#[derive(Debug, PartialEq, Eq)]
pub struct Corrected {
    pub id: i64,
    /// Of every record corrected, where similar ones were with it
    pub ids: Option<Vec<i64>>,
}

/// Characters that embed, override or mark a direction, which would show a name other than as typed
fn turns(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// The day a text gives, with the words where it isn't written as one, where there is none such, and the name it has in
/// the words where it is past the calendar's last
fn day(given: &str, unlike: &str, no_such: &str, what: &str) -> Result<Date, ActionError> {
    // a pattern's `$` stands before a line feed at the end too, and its `\d` for any script's digit
    let shape = given.strip_suffix('\n').unwrap_or(given);
    let written = shape.chars().count() == 10
        && shape.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        });
    if !written {
        return Err(wrong(unlike.to_owned()));
    }
    let found = Date::parse(given).ok_or_else(|| wrong(no_such.to_owned()))?;
    if i32::from(found.year) > LAST_YEAR {
        return Err(wrong(format!("{what} must be {LAST_YEAR} or earlier.")));
    }
    Ok(found)
}

fn too_long(field: &str, most: usize) -> ActionError {
    wrong(format!(
        "The {field} is too long (at most {most} characters)."
    ))
}

/// The fields as they are kept, each one given (`medications.check`). `own`: an entry of the person's own, which needs a
/// name and a start; a change is given all that Edit showed, the records' words among them
fn check(given: &Object, own: bool) -> Result<Object, ActionError> {
    let mut out = Object::new();
    for (field, most) in FIELDS {
        let value = match given.get(field) {
            None | Some(Value::Null) => continue,
            Some(Value::Str(value)) => value,
            Some(_) => return Err(wrong(format!("The {field} must be text."))),
        };
        let value: String = value.chars().filter(|&c| !turns(c)).collect();
        let value = match field {
            "note" | "reason" => strip(&value).to_owned(),
            _ => join_words(&value),
        };
        if matches!(field, "start" | "stop") {
            if !value.is_empty() {
                day(
                    &value,
                    &format!("Give the {field} date as YYYY-MM-DD."),
                    &format!("The {field} date doesn't exist."),
                    &format!("The {field} date"),
                )?;
            }
        } else if value.chars().count() > most {
            return Err(too_long(field, most));
        }
        out.insert(field, Value::Str(value));
    }
    if (own || out.contains_key("name")) && held(&out, "name")?.is_empty() {
        return Err(wrong("Give the medication's name."));
    }
    let (start, stop) = (held(&out, "start")?, held(&out, "stop")?);
    if own && start.is_empty() {
        return Err(wrong("Give the date it started."));
    }
    if !start.is_empty() && !stop.is_empty() && stop < start {
        return Err(wrong("The stop date is before the start date."));
    }
    Ok(out)
}

/// The times it was started again as they are kept: in order, none before the one before it ended
/// (`medications.check_again`)
fn check_again(given: Option<&Value>) -> Result<Vec<Value>, ActionError> {
    let items = match given {
        None | Some(Value::Null) => return Ok(Vec::new()),
        Some(Value::Array(items)) if items.len() <= AGAIN_MOST => items,
        Some(_) => return Err(wrong("The times it was started again aren't a list.")),
    };
    let mut out = Vec::with_capacity(items.len());
    let mut end: Option<String> = None;
    for (at, item) in items.iter().enumerate() {
        let Value::Object(item) = item else {
            return Err(wrong("A time it was started again isn't an object."));
        };
        let said = |key: &str| {
            let value = item.get(key).filter(|value| truthy(value));
            value.map(py_str).unwrap_or_default()
        };
        let (from, to) = (join_words(&said("from")), join_words(&said("to")));
        let reason = strip(&said("reason")).to_owned();
        for (one, needed) in [(&from, true), (&to, false)] {
            if needed || !one.is_empty() {
                day(
                    one,
                    "Give the dates as YYYY-MM-DD.",
                    "A date given doesn't exist.",
                    "A date given",
                )?;
            }
        }
        if reason.chars().count() > REASON_MOST {
            return Err(too_long("reason", REASON_MOST));
        }
        if (!to.is_empty() && to < from)
            || end.as_ref().is_some_and(|end| from < *end)
            || (at + 1 < items.len() && to.is_empty())
        {
            return Err(wrong("The times it was started again overlap."));
        }
        let reason = if to.is_empty() { "" } else { reason.as_str() };
        let anew = item.get("anew") == Some(&Value::Bool(true));
        out.push(period(&from, &to, reason, anew));
        end = Some(to);
    }
    Ok(out)
}

/// A time it was started again. `anew`: the records list a stop on that very day, which gives way to it
fn period(from: &str, to: &str, reason: &str, anew: bool) -> Value {
    let mut out = Object::from([
        ("from", text(from)),
        ("to", text(to)),
        ("reason", text(reason)),
    ]);
    if anew {
        out.insert("anew", Value::Bool(true));
    }
    Value::Object(out)
}

/// A stop given to a medication started again since is on or before the day it was first started again: none at all, or a
/// later one, would run over those times
fn check_stop(stop: &str, again: &[Value]) -> Result<(), ActionError> {
    let Some(first) = again.first() else {
        return Ok(());
    };
    let first = of_period(first, "from")?;
    if stop.is_empty() || stop > first {
        return Err(wrong(format!(
            "It was started again on {first}: give a stop date on that day or before it."
        )));
    }
    Ok(())
}

// ------------------------------------------------------------ the entries

/// The text at `key`, "" for none
fn held<'a>(body: &'a Object, key: &str) -> Result<&'a str, ActionError> {
    match body.get(key) {
        Some(Value::Str(value)) => Ok(value),
        None | Some(Value::Null) => Ok(""),
        Some(_) => Err(ActionError::Unreadable),
    }
}

/// A day of a time it was started again
fn of_period<'a>(period: &'a Value, key: &str) -> Result<&'a str, ActionError> {
    match period {
        Value::Object(period) => held(period, key),
        _ => Err(ActionError::Unreadable),
    }
}

/// The times an entry was started again
fn periods(body: &Object) -> Result<&[Value], ActionError> {
    match body.get("again") {
        Some(Value::Array(again)) => Ok(again),
        Some(again) if truthy(again) => Err(ActionError::Unreadable),
        _ => Ok(&[]),
    }
}

fn is_own(key: &str) -> bool {
    key.starts_with("own:")
}

/// An entry's row, opened
struct Row {
    id: i64,
    body: Object,
}

impl Row {
    fn own(&self) -> bool {
        self.body.get("own").is_some_and(truthy)
    }

    fn has(&self, key: &str) -> bool {
        matches!(self.body.get("key"), Some(Value::Str(held)) if held == key)
    }
}

fn object(w: &Write<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    match w.open(sealed) {
        Ok(Kept(Value::Object(body))) => Ok(body),
        _ => Err(ActionError::Unreadable),
    }
}

fn opened(w: &Write<'_>, id: i64, body: &Sealed<Kept>) -> Result<Row, ActionError> {
    let mut body = object(w, body)?;
    if let Some(again) = body.get("again").filter(|held| truthy(held)).map(in_order) {
        body.insert("again", again);
    }
    Ok(Row { id, body })
}

/// The first of the profile's entries that is asked for. Every one is read: one that can't be may be it
fn find(
    w: &Write<'_>,
    p: ProfileId,
    wanted: impl Fn(&Row) -> bool,
) -> Result<Option<Row>, ActionError> {
    let mut found = None;
    for row in med_entries::of_profile(w, p)? {
        let row = row?;
        let row = opened(w, row.id, &row.body)?;
        if found.is_none() && wanted(&row) {
            found = Some(row);
        }
    }
    Ok(found)
}

/// The person's own entry of this number
fn own_entry(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Row, ActionError> {
    let row = med_entries::get(w, p, id)?;
    let row = row.map(|row| opened(w, row.id, &row.body)).transpose()?;
    row.filter(Row::own)
        .ok_or_else(|| refused(Kind::Gone, NO_OWN))
}

/// Who a row says made or changed it
fn who<'a>(c: &Call<'a>) -> (Option<i64>, &'a str) {
    match c.by {
        By::Person { user, name, .. } => (Some(user.0), name),
        By::Program(_) | By::Removed { .. } => (None, ""),
    }
}

/// An entry written, as a new row where it has none
fn save(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: Option<i64>,
    body: Object,
) -> Result<i64, ActionError> {
    let (by, name) = who(c);
    let body = Kept(Value::Object(body));
    let id = match id {
        None => {
            let new = med_entries::New {
                id: None,
                body: &body,
                created_by: by,
                created_name: name,
                created: c.seconds(),
                changed_by: None,
                changed_name: None,
                changed: None,
            };
            med_entries::insert(w, p, &new)?
        }
        Some(id) => {
            let changes = [
                med_entries::Change::Body(&body),
                med_entries::Change::ChangedBy(by),
                med_entries::Change::ChangedName(Some(name)),
                med_entries::Change::Changed(Some(c.seconds())),
            ];
            med_entries::update(w, p, id, &changes)?;
            id
        }
    };
    w.bump(p)?;
    Ok(id)
}

/// An entry written; a change with nothing left in it is removed. Gives its row
fn keep(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: Option<i64>,
    body: Object,
) -> Result<Option<i64>, ActionError> {
    let fields = FIELDS.iter().map(|(field, _)| *field);
    let says = fields
        .chain(["own", "hidden", "again"])
        .any(|key| body.contains_key(key));
    if says {
        return save(w, c, p, id, body).map(Some);
    }
    if let Some(id) = id {
        med_entries::delete(w, p, id)?;
        w.bump(p)?;
    }
    Ok(None)
}

/// Writes an activity line as 0.4.2 writes these: without the session, which it notes only where a line is written once
/// for one
fn line(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    action: Action,
    detail: Object,
) -> Result<(), ActionError> {
    let by = match c.by {
        By::Person { user, name, ip, .. } => By::Person {
            user,
            name,
            session: None,
            ip,
        },
        by => by,
    };
    let c = Call { by, ..*c };
    gate::log(d, w, &c, Some(p), action, &Value::Object(detail))
}

/// What was done to a medication, never which
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
) -> Result<(), ActionError> {
    let detail = [("change", text(change))];
    line(d, w, c, p, Action::Medication, detail.into())
}

/// Asks the role before anything is checked, and then what was sent is checked by `first`. The records are put together
/// before the write lock is taken, so that an act under it finds them kept
fn ready<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    first: impl FnOnce() -> Result<T, ActionError>,
) -> Result<T, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let checked = first()?;
    d.records(c, p)?;
    Ok(checked)
}

// ------------------------------------------------------------ one's own

/// Adds a medication of the person's own, or puts back one they removed
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    new: &New<'_>,
) -> Result<Done<Entry>, ActionError> {
    let (fields, again) = ready(d, c, p, || {
        if new.links.len() > LINKS_MOST {
            let words = format!("At most {LINKS_MOST} documents are linked at once.");
            return Err(refused(Kind::Unprocessable, words));
        }
        let fields = check(&new.fields, true)?;
        let again = match new.key {
            Some(_) => check_again(new.again)?,
            None => Vec::new(),
        };
        Ok((fields, again))
    })?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let documents = linked_documents(d, w, c, p, new.links)?;
        let key = match new.key {
            None => format!("own:{}", random()?),
            Some(key) => {
                let hex = key.strip_suffix('\n').unwrap_or(key).strip_prefix("own:");
                let hex = hex.filter(|hex| (8..=32).contains(&hex.len()));
                if !hex
                    .is_some_and(|hex| hex.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
                {
                    return Err(wrong("That isn't an entry of your own to put back."));
                }
                if find(w, p, |row| row.has(key))?.is_some() {
                    return Err(wrong("That entry is here already."));
                }
                check_stop(held(&fields, "stop")?, &again)?;
                key.to_owned()
            }
        };
        let mut body = Object::from([("key", text(&key)), ("own", Value::Bool(true))]);
        body.extend(fields);
        if !again.is_empty() {
            body.insert("again", Value::Array(again));
        }
        let id = save(w, c, p, None, body)?;
        relink(d, w, c, p, id, documents)?;
        log(
            d,
            w,
            c,
            p,
            if new.key.is_some() {
                "own.back"
            } else {
                "own.add"
            },
        )?;
        Ok(Entry { id, key })
    })
}

/// Replaces the fields of a medication of the person's own. `was`: the version the page showed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<Entry>, ActionError> {
    let mut fields = Some(ready(d, c, p, || check(fields, true))?);
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let Row { id, body: had } = own_entry(w, p, id)?;
        if !versions::of_row(w, p, TABLE, id)?.same(TABLE, id, was) {
            return Err(refused(Kind::Stale, CHANGED));
        }
        let fields = fields.take().unwrap_or_default();
        let again = periods(&had)?;
        if held(&fields, "stop")? != held(&had, "stop")? {
            check_stop(held(&fields, "stop")?, again)?;
        }
        let key = held(&had, "key")?.to_owned();
        let (before, name) = (held(&had, "name")?, held(&fields, "name")?.to_owned());
        let same_stop = fields.get("stop") == had.get("stop");
        let mut body = Object::from([("key", text(&key)), ("own", Value::Bool(true))]);
        body.extend(fields);
        if !again.is_empty() {
            body.insert("again", Value::Array(again.to_vec()));
        }
        if let Some(marked) = had.get("marked").filter(|held| same_stop && truthy(held)) {
            body.insert("marked", marked.clone());
        }
        save(w, c, p, Some(id), body)?;
        if !before.is_empty() && before != name {
            follow::renamed(w, p, before, &name)?;
        }
        log(d, w, c, p, "own.change")?;
        Ok(Entry { id, key })
    })
}

/// Removes a medication of the person's own. Its doses and schedules stay, by its key, and its links to documents go
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Removed>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let mut was = own_entry(w, p, id)?.body;
        let hash = doc_links::rec_hash(&source_keys(d, c), &reference(id));
        let mut rows = Vec::new();
        for row in link_rows::of_profile(w, p)? {
            let row = row?;
            if row.rec_hash == hash {
                rows.push(row.id);
            }
        }
        let mut links = Vec::new();
        if !rows.is_empty()
            && let Some(now) = d.within(w, c, p, Mode::Shown)?
        {
            let filed = &now.records.filed().links;
            for doc in doc_list::listed(now.records.records()).keys() {
                let of = filed.get(doc).map(Vec::as_slice).unwrap_or_default();
                if links.len() < LINKS_MOST && of.iter().any(|link| *link.hash == *hash) {
                    links.push(doc.to_string());
                }
            }
        }
        med_entries::delete(w, p, id)?;
        w.bump(p)?;
        for &row in &rows {
            link_rows::delete(w, p, row)?;
        }
        if !rows.is_empty() {
            w.bump(p)?;
        }
        log(d, w, c, p, "own.delete")?;
        was.remove("own");
        let key = held(&was, "key")?.to_owned();
        Ok(Removed { key, was, links })
    })
}

// ------------------------------------------------------------ its documents

fn source_keys(d: &Desk, c: &Call<'_>) -> SourceKeys {
    SourceKeys::from(d.ctx(c).pepper)
}

/// How a link names a medication of the person's own
fn reference(id: i64) -> Value {
    doc_links::own_reference("med", &int(id))
}

/// The key each of these documents is kept under, read before anything is written. One that is no document of the
/// profile's any more is left out without a word
fn linked_documents(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    links: &[String],
) -> Result<Vec<String>, ActionError> {
    if links.is_empty() {
        return Ok(Vec::new());
    }
    let Some(now) = d.within(w, c, p, Mode::Shown)? else {
        return Ok(Vec::new());
    };
    let listed = doc_list::listed(now.records.records());
    let keys = &now.records.filed().keys;
    let mut asked = BTreeSet::new();
    let links = links.iter().filter(|&doc| asked.insert(doc));
    let links = links.filter(|doc| listed.contains_key(doc.as_str()));
    let found = links.filter_map(|doc| keys.get(doc.as_str()).filter(|key| !key.is_empty()));
    Ok(found.cloned().collect())
}

/// Links the documents of these keys to entry `id`, as the person's own links, and logs it as Link is
fn relink(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    documents: Vec<String>,
) -> Result<(), ActionError> {
    if documents.is_empty() {
        return Ok(());
    }
    let keys = source_keys(d, c);
    let (named, hash) = (reference(id), doc_links::rec_hash(&keys, &reference(id)));
    // each document's rows are counted once: the profile may have thousands
    let (mut all, mut of_document) = (0, std::collections::HashMap::<String, usize>::new());
    let mut had = std::collections::HashMap::new();
    for row in link_rows::of_profile(w, p)? {
        let row = row?;
        all += 1;
        if row.rec_hash == hash {
            had.insert(row.doc_hash.clone(), (row.id, row.state));
        }
        *of_document.entry(row.doc_hash).or_default() += 1;
    }
    let mut n = 0;
    for key in documents {
        let doc_hash = keys.hash(&key);
        let of = of_document.entry(doc_hash.clone()).or_default();
        match had.remove(&doc_hash) {
            Some((_, state)) if state == "linked" => continue,
            // a link of the import's that was hidden, which the import no longer makes
            Some((row, _)) => {
                link_rows::delete(w, p, row)?;
                *of = of.saturating_sub(1);
                all -= 1;
            }
            None => {}
        }
        if *of >= doc_links::LINKS_MOST {
            return Err(wrong("A document links to at most 200 records."));
        }
        if all >= doc_links::PROFILE_LINKS_MOST {
            return Err(wrong(
                "A profile keeps at most 20,000 links between documents and records.",
            ));
        }
        let body = Object::from([("doc", Value::Str(key)), ("rec", named.clone())]);
        let new = link_rows::New {
            id: None,
            doc_hash: &doc_hash,
            rec_hash: &hash,
            body: &Kept(Value::Object(body)),
            state: "linked",
            created_by: who(c).0,
            created: c.seconds(),
        };
        link_rows::insert(w, p, &new)?;
        w.bump(p)?;
        *of += 1;
        all += 1;
        n += 1;
    }
    if n > 0 {
        let detail = Object::from([("change", text("link")), ("count", int(n))]);
        line(d, w, c, p, Action::Documents, detail)?;
    }
    Ok(())
}

// ------------------------------------------------------------ a change to the records'

/// What the records say of their medication of this key, whatever the person made of it: what Edit starts from
fn listed(d: &Desk, c: &Call<'_>, now: &Opened, key: &str) -> Result<Option<Object>, ActionError> {
    let all = meds::history(now.records.records(), &d.ctx(c))?;
    Ok(all.iter().find(|med| med.key == key).map(meds::listed))
}

/// [`listed`], or the refusal where the records have none
fn must_list(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
) -> Result<Object, ActionError> {
    let now = d.within(w, c, p, Mode::Shown)?;
    let found = now.map(|now| listed(d, c, &now, key)).transpose()?;
    found
        .flatten()
        .ok_or_else(|| refused(Kind::Gone, NO_LISTED))
}

/// The day a medication is over by the records: its stop, or the day it was last listed; "" while it is listed
fn over(was: &Object) -> Result<&str, ActionError> {
    let stop = held(was, "stop")?;
    if !stop.is_empty() {
        return Ok(stop);
    }
    Ok(last_listed(held(was, "status")?).unwrap_or_default())
}

/// Changes what the list says of a medication of the records: `fields` are all that Edit showed, and those as the
/// records have them aren't kept. With none left it is as listed again, and the times it was started again after the
/// person's stop go with it; `again` are those times as they were, its undo. `was`: the version the page showed, "" for
/// one not changed yet
pub fn change_listed(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
    fields: &Object,
    again: Option<&Value>,
    was: Option<&str>,
) -> Result<Done<Changed>, ActionError> {
    let (fields, again) = ready(d, c, p, || {
        let fields = check(fields, false)?;
        let again = again.filter(|given| **given != Value::Null);
        Ok((
            fields,
            again.map(|given| check_again(Some(given))).transpose()?,
        ))
    })?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let says = must_list(d, w, c, p, key)?;
        let row = find(w, p, |row| !row.own() && row.has(key))?;
        let same = match &row {
            None => was == Some(""),
            Some(row) => versions::of_row(w, p, TABLE, row.id)?.same(TABLE, row.id, was),
        };
        if !same {
            return Err(refused(Kind::Stale, CHANGED));
        }
        let (id, before) = match row {
            Some(row) => (Some(row.id), Some(row.body)),
            None => (None, None),
        };
        let fresh = || Object::from([("key", text(key))]);
        let mut body = before.clone().unwrap_or_else(fresh);
        let had = body.clone();
        for (field, _) in FIELDS {
            body.remove(field);
        }
        let mut any = false;
        for (field, value) in fields.iter() {
            let empty = matches!(value, Value::Str(value) if value.is_empty());
            let as_listed = match says.get(field.as_str()) {
                Some(listed) => value == listed,
                None => empty,
            };
            // a name or a start taken away is no change: the records' stays
            if !as_listed && !(empty && matches!(field.as_str(), "name" | "start")) {
                body.insert(field.as_str().to_owned(), value.clone());
                any = true;
            }
        }
        if let Some(again) = &again {
            body.remove("again");
            if !again.is_empty() {
                body.insert("again", Value::Array(again.clone()));
            }
        } else if had.contains_key("stop") && !any {
            body.remove("again");
        }
        if again.is_some() || body.get("stop") != had.get("stop") {
            let stop = match body.contains_key("stop") {
                true => held(&body, "stop")?,
                false => over(&says)?,
            };
            check_stop(stop, periods(&body)?)?;
        }
        let id = keep(w, c, p, id, body)?;
        let change = if id.is_some() {
            "listed.change"
        } else {
            "listed.back"
        };
        log(d, w, c, p, change)?;
        Ok(Changed { id, was: before })
    })
}

/// Leaves a medication of the records out of the list, its records kept, or shows it again
pub fn hide(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
    hidden: bool,
) -> Result<Done<Changed>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        must_list(d, w, c, p, key)?;
        let row = find(w, p, |row| !row.own() && row.has(key))?;
        let (id, was) = match row {
            Some(row) => (Some(row.id), Some(row.body)),
            None => (None, None),
        };
        let fresh = || Object::from([("key", text(key))]);
        let mut body = was.clone().unwrap_or_else(fresh);
        body.remove("hidden");
        if hidden {
            body.insert("hidden", Value::Bool(true));
        }
        let id = keep(w, c, p, id, body)?;
        log(
            d,
            w,
            c,
            p,
            if hidden { "listed.hide" } else { "listed.show" },
        )?;
        Ok(Changed { id, was })
    })
}

// ------------------------------------------------------------ stopped, and started again

/// The records now, and the medication of this key among those listed
fn listed_now(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
) -> Result<(Opened, Med), ActionError> {
    let now = d.within(w, c, p, Mode::Shown)?;
    let found = now.and_then(|now| {
        let med = now.records.medications().iter().find(|med| med.key == key);
        let med = med.cloned()?;
        Some((now, med))
    });
    found.ok_or_else(|| refused(Kind::Gone, NO_MED))
}

/// What an entry has of what Stopped taking and Started again change
fn taking(body: Option<&Object>) -> Object {
    let held = |key: &&'static str| Some((*key, body?.get(key)?.clone()));
    TAKING.iter().filter_map(held).collect()
}

/// The entry of this key and its body, a new change's where there is none
fn entry_of(
    w: &Write<'_>,
    p: ProfileId,
    key: &str,
) -> Result<(Option<i64>, Object, Object), ActionError> {
    match find(w, p, |row| row.has(key))? {
        Some(row) => Ok((Some(row.id), taking(Some(&row.body)), row.body)),
        None if is_own(key) => Err(refused(Kind::Gone, NO_MED)),
        None => Ok((None, Object::new(), [("key", text(key))].into())),
    }
}

/// The day a person gave, in the words of what they did on it
fn day_given(given: &str, what: &str) -> Result<(), ActionError> {
    day(
        given,
        &format!("Give the day it {what} as YYYY-MM-DD."),
        "That day doesn't exist.",
        "That day",
    )?;
    Ok(())
}

/// The latest day it is anywhere, fourteen hours ahead of UTC
fn latest_day(c: &Call<'_>) -> Option<Date> {
    const AHEAD: i64 = 14 * 3600;
    // 1970-01-01's day number
    Date::from_ordinal((c.seconds() + AHEAD).div_euclid(86_400) + 719_163)
}

/// The person's time zone: what is set for them, or for every new person; else the server's or the phone's
fn zone_of(d: &Desk, c: &Call<'_>, now: &Opened) -> Zone {
    let settings = Settings::resolve(&now.rows, None, who(c).0, d.edition);
    Zone::named(settings.text("dates.timeZone")).unwrap_or_else(|| c.zone.clone())
}

/// A time it was started again, with its end another
fn ended(one: &Value, to: &str, reason: Option<&str>) -> Result<Value, ActionError> {
    let Value::Object(one) = one else {
        return Err(ActionError::Unreadable);
    };
    let mut one = one.clone();
    one.insert("to", text(to));
    if let Some(reason) = reason {
        one.insert("reason", text(reason));
    }
    Ok(Value::Object(one))
}

/// Marks a current medication, the person's own or the records', stopped on a day, its history kept. A stop to come and a
/// start to come give way to it. Gives what its entry had before, for [`put_taking`]
pub fn stop(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    sent: &Stop<'_>,
) -> Result<Done<Object>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let (now, med) = listed_now(d, w, c, p, sent.key)?;
        let today = c.day_in(c.zone);
        let Some(known) = lead(&med.spans).filter(|_| current(&med, today)) else {
            return Err(wrong("It's listed as stopped already."));
        };
        let given = sent.day;
        day_given(given, "stopped")?;
        let iso = today.isoformat();
        // (in every strength)
        let runs = |span: &&Span| span.from <= iso && span.runs(today);
        let since = med.spans.iter().filter(runs).map(|span| &span.from);
        let since = since.fold(&known.from, |since, from| since.max(from));
        if given < since.as_str() {
            return Err(wrong(format!(
                "It was taken from {since}: give that day or a later one."
            )));
        }
        let reason = strip(sent.reason);
        if reason.chars().count() > REASON_MOST {
            return Err(too_long("reason", REASON_MOST));
        }
        let (id, before, mut body) = entry_of(w, p, sent.key)?;
        // a start to come gives way too
        let mut again = Vec::new();
        for one in periods(&body)? {
            if of_period(one, "from")? <= given {
                again.push(one.clone());
            }
        }
        body.remove("again");
        let has = !again.is_empty();
        let last_to = again.last().map(|one| of_period(one, "to")).transpose()?;
        let taken = last_to.is_some_and(|to| to.is_empty() || to > iso.as_str());
        let stopped = held(&body, "stop")?;
        if taken {
            if let Some(last) = again.last_mut() {
                *last = ended(last, given, Some(reason))?;
            }
        } else if has || (!stopped.is_empty() && stopped <= iso.as_str()) {
            // stopped before, and the records list it again since: the time it is taken since then ends, the stop before
            // kept on the listing it was made on
            if again.len() >= AGAIN_MOST {
                return Err(wrong(
                    "It has been stopped and started again too many times to keep another.",
                ));
            }
            let mut runs = meds::periods(&med).into_iter().map(|(from, _)| from);
            let mut from = runs
                .rfind(|from| from.as_str() <= given)
                .unwrap_or_default();
            // (listed again the day after, it's one time with the one before)
            from = from.max(stopped.to_owned());
            for one in &again {
                from = from.max(of_period(one, "to")?.to_owned());
            }
            again.push(period(&from, given, reason, false));
        } else {
            body.insert("stop", text(given));
            body.insert("status", text("Stopped"));
            body.insert("reason", text(reason));
            if reason.is_empty() && !body.get("own").is_some_and(truthy) {
                body.remove("reason");
            }
        }
        if !again.is_empty() {
            body.insert("again", Value::Array(again));
        }
        let ahead = match sent.ahead {
            Some(true) => true,
            Some(false) => latest_day(c).is_some_and(|last| *given > *last.isoformat()),
            None => *given > *c.day_in(&zone_of(d, c, &now)).isoformat(),
        };
        let mut marked = Object::from([("day", text(given)), ("at", int(c.seconds()))]);
        if ahead {
            marked.insert("ahead", Value::Bool(true));
        }
        body.insert("marked", Value::Object(marked));
        keep(w, c, p, id, body)?;
        log(d, w, c, p, "taking.stop")?;
        Ok(before)
    })
}

/// Takes a stopped medication again from a day on or after it stopped, the history before it kept. A start to come gives
/// way to this one. Gives what its entry had before, for [`put_taking`]
pub fn start(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
    given: &str,
) -> Result<Done<Object>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let (_, med) = listed_now(d, w, c, p, key)?;
        let Some(known) = lead(&med.spans) else {
            return Err(wrong("It has no dates to start again from."));
        };
        if med.stop.is_none() && current(&med, c.day_in(c.zone)) {
            return Err(wrong("It's listed as taken now."));
        }
        day_given(given, "started again")?;
        let said = |day: &Option<String>| day.clone().filter(|day| !day.is_empty());
        let stopped = said(&med.stop);
        let did = if stopped.is_some() {
            "stopped"
        } else {
            "was last listed"
        };
        let over = stopped.or_else(|| said(&known.to));
        let over = over.unwrap_or_else(|| known.from.clone());
        if given < over.as_str() {
            return Err(wrong(format!(
                "It {did} on {over}: give that day or a later one."
            )));
        }
        let (id, before, mut body) = entry_of(w, p, key)?;
        let had = periods(&body)?;
        if had.len() >= AGAIN_MOST {
            return Err(wrong(
                "It has been started again too many times to keep another.",
            ));
        }
        let mut again = Vec::new();
        for one in had {
            // one to come gives way
            if of_period(one, "from")? <= given {
                again.push(one.clone());
            }
        }
        if let Some(last) = again.last_mut() {
            let to = of_period(last, "to")?;
            if to.is_empty() || to > given {
                // started before, and over since by the records' own end
                let to = over.as_str().max(of_period(last, "from")?).to_owned();
                *last = ended(last, &to, None)?;
            }
        }
        let halts = |span: &Span| {
            span.from == given && !span.again() && !span.unlisted() && span.till() <= given
        };
        again.push(period(given, "", "", med.spans.iter().any(halts)));
        body.insert("again", Value::Array(again));
        keep(w, c, p, id, body)?;
        log(d, w, c, p, "taking.again")?;
        Ok(before)
    })
}

/// Undoes [`stop`] or [`start`]: the stop, reason, status and times started again as they were, `was` being what that
/// gave. What it lacks is taken away
pub fn put_taking(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
    was: &Object,
) -> Result<Done<()>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let only = ["stop", "reason", "status"].into_iter();
        let only = only.filter_map(|field| Some((field, was.get(field)?.clone())));
        let fields = check(&only.collect(), false)?;
        let again = check_again(was.get("again"))?;
        let row = find(w, p, |row| row.has(key))?;
        if row.is_none() {
            // an own one without its entry is none, and one of the records' has to be listed
            if is_own(key) {
                return Err(refused(Kind::Gone, NO_MED));
            }
            listed_now(d, w, c, p, key)?;
        }
        let (id, mut body) = match row {
            Some(row) => (Some(row.id), row.body),
            None => (None, [("key", text(key))].into()),
        };
        for gone in TAKING {
            body.remove(gone);
        }
        let marked = body.remove("marked").filter(truthy);
        body.extend(fields);
        let last = again.last().map(|one| of_period(one, "to")).transpose()?;
        let last = last.filter(|to| !to.is_empty()).map(text);
        let last = last.or_else(|| body.get("stop").cloned());
        if !again.is_empty() {
            // after the stop they come with, or the records' where they come with none
            let now = match body.contains_key("stop") {
                true => None,
                false => d.within(w, c, p, Mode::Shown)?,
            };
            let says = now.map(|now| listed(d, c, &now, key)).transpose()?;
            let stop = match says.as_ref().and_then(Option::as_ref) {
                Some(says) => over(says)?,
                None => held(&body, "stop")?,
            };
            check_stop(stop, &again)?;
            body.insert("again", Value::Array(again));
        }
        if let Some(marked) = marked {
            let Value::Object(mark) = &marked else {
                return Err(ActionError::Unreadable);
            };
            // it is of the stop put back
            if mark.get("day") == last.as_ref() {
                body.insert("marked", marked);
            }
        }
        keep(w, c, p, id, body)?;
        log(d, w, c, p, "taking.back")
    })
}

// ------------------------------------------------------------ its records corrected

/// The profile's medications as the records have them, those the person hid among them: what hangs on one follows it too
fn with_hidden(d: &Desk, c: &Call<'_>, now: Option<&Opened>) -> Result<Vec<Med>, ActionError> {
    let Some(now) = now else {
        return Ok(Vec::new());
    };
    let mut entries = meds::entries(&now.rows.med_entries, &|_| String::new())?;
    let mut any = false;
    for MedEntry(entry) in &mut entries {
        any |= entry.remove("hidden").is_some();
    }
    if !any {
        return Ok(now.records.medications().to_vec());
    }
    let listed = meds::list(now.records.records(), &entries, &d.ctx(c))?;
    Ok(listed.medications)
}

/// A record as it came in, and its details
struct Came {
    event: Event,
    detail: Option<Value>,
}

impl Came {
    fn at(&self, key: &str) -> Value {
        let value = self.event.get(key);
        value.map_or(Value::Null, |value| value.into_owned())
    }

    /// What a correction keeps of it, for the page
    fn was(&self) -> Value {
        let keys = ["k", "t", "title"].into_iter();
        Value::Object(keys.map(|key| (key, self.at(key))).collect())
    }

    fn is_med(&self) -> bool {
        matches!(&*self.event.kind, "med" | "rx")
    }
}

fn came(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Came, ActionError> {
    let row = events::get(w, p, id)?.ok_or_else(|| wrong(NO_EVENT))?;
    // without the names the app keeps in a record as it puts them together
    let ours = |key: &str| key.starts_with('_') || matches!(key, "keyDoc" | "folded");
    let body = object(w, &row.body)?.into_iter();
    let body = body.filter(|(key, _)| !ours(key.as_str()));
    let body = body.map(|(key, value)| (key.as_str().to_owned(), value));
    let detail = match &row.detail {
        Some(detail) => w.open(detail).map(|detail| Some(detail.0)),
        None => Ok(None),
    };
    Ok(Came {
        event: Event::read(body.collect(), &mut Unread::default()),
        detail: detail.map_err(|_| ActionError::Unreadable)?,
    })
}

/// A record of a medication: this profile has none such where it is another's
fn med_record(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Came, ActionError> {
    let came = came(w, p, id)?;
    came.is_med().then_some(came).ok_or_else(|| wrong(NO_EVENT))
}

/// The records that look like record `id`, as the page shows it: of the same source, kind and title
fn similar(now: Option<&Opened>, id: i64) -> Result<BTreeSet<i64>, ActionError> {
    let records = now.map(|now| now.records.records());
    let shown = |event: &&Event| !event.rest.get("synthetic").is_some_and(truthy);
    let found = records.and_then(|records| {
        let mut all = records.events.iter().filter(shown);
        Some((records, all.find(|event| event.id == id)?))
    });
    let (records, like) = found.ok_or_else(|| wrong(NO_EVENT))?;
    let source = |event: &Event| {
        let Some(Value::Object(imports)) = records.rest.get("imports") else {
            return None;
        };
        let Value::Object(import) = imports.get(&event.import?.to_string())? else {
            return None;
        };
        Some((import.get("origin")?.clone(), import.get("format")?.clone()))
    };
    let title = |event: &Event| casefold(strip(event.title.as_deref().unwrap_or_default()));
    let (of, named) = (source(like), title(like));
    let all = records.events.iter().filter(shown);
    let all = all.filter(|event| event.id != id && event.kind == like.kind);
    let all = all.filter(|event| title(event) == named && source(event) == of);
    Ok(all.map(|event| event.id).collect())
}

/// Sixteen hex digits at random
fn random() -> Result<String, ActionError> {
    let mut bytes = [0; 8];
    getrandom::fill(&mut bytes).map_err(|_| StoreError::Vault(VaultError::NoRandom))?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

/// What a correction holds, {} for nothing
fn value_of(w: &Write<'_>, value: Option<&Sealed<Kept>>) -> Result<Object, ActionError> {
    let Some(value) = value else {
        return Ok(Object::new());
    };
    match w.open(value) {
        Ok(Kept(Value::Object(value))) => Ok(value),
        Ok(Kept(value)) if !truthy(&value) => Ok(Object::new()),
        _ => Err(ActionError::Unreadable),
    }
}

/// What a correction's rename moved, as it is stored; None for nothing
fn moved_of(value: &Object) -> Result<Option<&Object>, ActionError> {
    match value.get("moved") {
        Some(Value::Object(moved)) if !moved.is_empty() => Ok(Some(moved)),
        Some(held) if truthy(held) => Err(ActionError::Unreadable),
        _ => Ok(None),
    }
}

/// Writes a correction in place of any other of the same kind of the same record. What a rename before it moved goes
/// back when this one is undone
fn correct(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    action: &str,
    (key, other): (&str, Option<&str>),
    mut value: Object,
) -> Result<i64, ActionError> {
    let pepper = d.ctx(c).pepper;
    let hash = |key: &str| lookup(pepper, Label::EditTarget, key.as_bytes());
    let (target, other_target) = (hash(key), other.map(hash));
    let mut gone = Vec::new();
    for row in edits::of_profile(w, p)? {
        let row = row?;
        let same = row.target == target && row.action == action;
        if !same || (other.is_some() && row.other != other_target) {
            continue;
        }
        if let Some(moved) = moved_of(&value_of(w, row.value.as_ref())?)? {
            let had = moved_of(&value)?.cloned().unwrap_or_default();
            let both = follow::merged(&had, moved, w.of_a_phone())?;
            value.insert("moved", Value::Object(both));
        }
        gone.push(row.id);
    }
    for id in gone {
        edits::delete(w, p, id)?;
    }
    let other_key = other.map(str::to_owned);
    let new = edits::New {
        id: None,
        target: &target,
        target_key: &key.to_owned(),
        action,
        other: other_target.as_deref(),
        other_key: other_key.as_ref(),
        value: Some(&Kept(Value::Object(value))),
        created_by: who(c).0,
        at: c.seconds(),
    };
    let id = edits::insert(w, p, &new)?;
    w.bump(p)?;
    Ok(id)
}

/// Gives a medication's record another title, and at once those of `also`, which look like it. What hangs on the
/// medication goes with it to the one its newest record is in then, and the correction keeps what was moved.
///
/// A phone's moves more than that (`phone_undo.corrected`), and isn't this one
pub fn rename(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    title: &str,
    also: &[i64],
) -> Result<Done<Corrected>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    if d.edition == records::Edition::Phone {
        return later();
    }
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let before = d.within(w, c, p, Mode::Shown)?;
        let was = with_hidden(d, c, before.as_ref())?;
        let mut asked = BTreeSet::from([event]);
        let others: Vec<i64> = also
            .iter()
            .copied()
            .filter(|&id| asked.insert(id))
            .collect();
        if others.len() > SIMILAR_MOST {
            return Err(wrong(format!(
                "At most {SIMILAR_MOST} similar entries can be changed at once."
            )));
        }
        if !also.is_empty() {
            let alike = similar(before.as_ref(), event)?;
            if others.iter().any(|id| !alike.contains(id)) {
                return Err(wrong(
                    "Some of those entries aren't like this one any more; open it again to see them.",
                ));
            }
        }
        drop(before);
        let batch = (!others.is_empty()).then(random).transpose()?;
        let first = med_record(w, p, event)?;
        let title = strip(title);
        if title.is_empty() || title.chars().count() > TITLE_MOST {
            return Err(wrong(format!(
                "Give a title of 1 to {TITLE_MOST} characters."
            )));
        }
        let write = |one: &Came| {
            let mut value = Object::from([("was", one.was())]);
            if let Some(batch) = &batch {
                value.insert("batch", text(batch));
            }
            value.insert("title", text(title));
            correct(d, w, c, p, "rename", (&key_of(&one.event), None), value)
        };
        let id = write(&first)?;
        let mut ids = vec![id];
        for &other in &others {
            ids.push(write(&came(w, p, other)?)?);
        }
        let now = with_hidden(d, c, d.within(w, c, p, Mode::Shown)?.as_ref())?;
        let moved = follow::follow(w, p, &was, &now, None)?;
        // (two records of one key have one correction, the last: there is none to keep it with, as 0.4.2 has it)
        if !moved.is_empty()
            && let Some(row) = edits::get(w, p, id)?
        {
            let mut value = value_of(w, row.value.as_ref())?;
            let had = moved_of(&value)?.cloned().unwrap_or_default();
            let both = follow::merged(&had, &moved.stored(), w.of_a_phone())?;
            value.insert("moved", Value::Object(both));
            let value = Kept(Value::Object(value));
            edits::update(w, p, id, &[edits::Change::Value(Some(&value))])?;
        }
        let mut detail = Object::from([
            ("action", text("rename")),
            ("title", first.at("title")),
            ("to", text(title)),
        ]);
        let ids = (!also.is_empty()).then_some(ids);
        if let Some(ids) = &ids {
            let others = i64::try_from(ids.len()).unwrap_or(i64::MAX) - 1;
            detail.insert("similar", int(others));
        }
        line(d, w, c, p, Action::Edit, detail)?;
        Ok(Corrected { id, ids })
    })
}

/// Whether a record with details `a` that one with details `b` is merged into would no longer show the file that one
/// holds: it has another of its own, or details of another type, which show none
fn loses_file(now: Option<&Opened>, a: (i64, Option<&Value>), b: (i64, Option<&Value>)) -> bool {
    let at = |of: Option<&Value>, key: &str| match of {
        Some(Value::Object(of)) => of.get(key).filter(|value| truthy(value)).cloned(),
        _ => None,
    };
    let file = || Some(text("file"));
    let theirs = at(b.1, "url");
    if at(b.1, "type") != file() || theirs.is_none() {
        return false;
    }
    if at(a.1, "type").is_some_and(|kind| Some(kind) != file()) {
        return true;
    }
    let mine = at(a.1, "url");
    if mine.is_none() || mine == theirs {
        return false;
    }
    // two copies of one file are as one
    let Some(now) = now else { return true };
    let listed = doc_list::listed(now.records.records());
    let sha = |id: i64| {
        let (doc, _) = listed.iter().find(|(_, doc)| doc.events.contains(&id))?;
        let row = now.rows.documents.iter().find(|row| row.id == *doc)?;
        row.sha.as_deref().filter(|sha| !sha.is_empty())
    };
    let first = sha(a.0);
    first.is_none() || first != sha(b.0)
}

/// Folds record `other` into a medication's record `event`, so that the two are one. What hangs on either stays by the
/// key it has. Its undo is [`separate`]. A phone has no such correction
pub fn merge(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    other: Option<i64>,
) -> Result<Done<Corrected>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    if d.edition == records::Edition::Phone {
        return Err(refused(Kind::Gone, "Not found."));
    }
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let first = med_record(w, p, event)?;
        let Some(other) = other.filter(|&other| other != event) else {
            return Err(wrong("Choose another event to merge with this one."));
        };
        let second = came(w, p, other)?;
        if matches!(&*second.event.kind, "lab" | "labitem") {
            return Err(wrong(
                "A lab draw can be merged only with another lab draw, and a lab result only with another lab result.",
            ));
        }
        {
            // as shown: with the file of one merged in before
            let now = d.within(w, c, p, Mode::Shown)?;
            let details = now.as_ref().map(|now| &now.records.records().details);
            let shown = |id: i64, one: &'_ Came| {
                let shown = details.and_then(|details| details.get(&id.to_string()));
                shown
                    .filter(|value| truthy(value))
                    .cloned()
                    .or(one.detail.clone())
            };
            let (a, b) = (shown(event, &first), shown(other, &second));
            if loses_file(now.as_ref(), (event, a.as_ref()), (other, b.as_ref())) {
                let holds =
                    matches!(&a, Some(Value::Object(a)) if a.get("type") == Some(&text("file")));
                let why = match holds {
                    true => {
                        "Each of these records holds a document, and a record can hold only one"
                    }
                    false => "The other record holds a document, and this one can't show it",
                };
                return Err(wrong(format!(
                    "{why}, so they weren't merged. To keep them together, open the document and use Link a record."
                )));
            }
        }
        let keys = (key_of(&first.event), key_of(&second.event));
        if keys.0 == keys.1 {
            return Err(wrong(
                "These two events can't be told apart, so they can't be merged.",
            ));
        }
        let value = Object::from([("was", first.was()), ("other", second.was())]);
        let id = correct(d, w, c, p, "merge", (&keys.0, Some(&keys.1)), value)?;
        let detail = Object::from([("action", text("merge")), ("title", first.at("title"))]);
        line(d, w, c, p, Action::Edit, detail)?;
        Ok(Corrected { id, ids: None })
    })
}

/// Undoes a [`rename`] or a [`merge`] of a medication's records, with those made at once with it, so that they are apart
/// again. What a rename moved goes back where it was, unless it has been moved since, and what hangs on a medication that
/// is gone with it follows its records. Gives how many corrections went
pub fn separate(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    edit: i64,
) -> Result<Done<usize>, ActionError> {
    ready(d, c, p, || Ok(()))?;
    if d.edition == records::Edition::Phone {
        return later();
    }
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let none = || refused(Kind::Gone, NO_EDIT);
        let row = edits::get(w, p, edit)?.ok_or_else(none)?;
        let value = value_of(w, row.value.as_ref())?;
        let Some(Value::Object(said)) = value.get("was") else {
            return Err(none());
        };
        let of_a_med = matches!(said.get("k"), Some(Value::Str(k)) if k == "med" || k == "rx");
        let renames = row.action == "rename";
        if !of_a_med || !(renames || row.action == "merge") {
            return Err(none());
        }
        let was = match renames {
            true => with_hidden(d, c, d.within(w, c, p, Mode::Shown)?.as_ref())?,
            false => Vec::new(),
        };
        let mut moved = moved_of(&value)?.cloned().unwrap_or_default();
        let mut gone = vec![edit];
        if let Some(batch) = value.get("batch").filter(|batch| truthy(batch)) {
            for other in edits::of_profile(w, p)? {
                let other = other?;
                if other.id == edit {
                    continue;
                }
                let theirs = value_of(w, other.value.as_ref())?;
                if theirs.get("batch") == Some(batch) {
                    gone.push(other.id);
                    if let Some(more) = moved_of(&theirs)? {
                        moved = follow::merged(&moved, more, w.of_a_phone())?;
                    }
                }
            }
        }
        for &id in &gone {
            edits::delete(w, p, id)?;
        }
        w.bump(p)?;
        if renames {
            follow::back(w, p, &Moved::read(&moved, w.of_a_phone())?)?;
            let now = with_hidden(d, c, d.within(w, c, p, Mode::Shown)?.as_ref())?;
            let only = Left {
                still_there: true,
                ..Left::default()
            };
            follow::follow(w, p, &was, &now, Some(&only))?;
        }
        let mut detail = Object::from([
            ("action", text(&row.action)),
            ("title", said.get("title").cloned().unwrap_or(Value::Null)),
            ("undone", Value::Bool(true)),
        ]);
        if gone.len() > 1 {
            let with = i64::try_from(gone.len()).unwrap_or(i64::MAX) - 1;
            detail.insert("with", int(with));
        }
        line(d, w, c, p, Action::Edit, detail)?;
        Ok(gone.len())
    })
}
