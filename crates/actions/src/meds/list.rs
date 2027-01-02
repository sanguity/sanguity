//! The medication list: a person's own, and their changes to the records'
//!
//! A person's own medication is an entry with a key of its own, kept for good. A change is found by the key of the
//! records' medication it is of, whose records stay as they are: only what differs from them is kept.

use std::collections::BTreeSet;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::text::{decimal, join_words, strip};
use records::assemble::Mode;
use records::docs::{links as doc_links, list as doc_list};
use records::meds::list::in_order;
use store::activity::Action;
use store::error::StoreError;
use store::rows::entries::{doc_links as link_rows, med_entries};
use store::rows::people::Role;
use store::rows::{ProfileId, versions};
use store::sealed::{Kept, Sealed};
use store::tx::Write;
use vault::error::VaultError;
use vault::lookup::SourceKeys;

use super::follow::{self};
use crate::call::{By, Call};
use crate::desk::Desk;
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
/// The times a medication can have been started again
const AGAIN_MOST: usize = 100;
/// The documents an entry put back is linked to again
const LINKS_MOST: usize = 500;
const LAST_YEAR: i32 = 2200;
const TABLE: &str = "med_entries";

const NO_OWN: &str = "No such medication of your own.";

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

/// Changes what the list says of a medication of the records: `fields` are all that Edit showed, and those as the
/// records have them aren't kept. With none left it is as listed again, and the times it was started again after the
/// person's stop go with it; `again` are those times as they were, its undo. `was`: the version the page showed, "" for
/// one not changed yet
pub fn change_listed(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _fields: &Object,
    _again: Option<&Value>,
    _was: Option<&str>,
) -> Result<Done<Changed>, ActionError> {
    later()
}

/// Leaves a medication of the records out of the list, its records kept, or shows it again
pub fn hide(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _hidden: bool,
) -> Result<Done<Changed>, ActionError> {
    later()
}

// ------------------------------------------------------------ stopped, and started again

/// Marks a current medication, the person's own or the records', stopped on a day, its history kept. A stop to come and a
/// start to come give way to it. Gives what its entry had before, for [`put_taking`]
pub fn stop(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _sent: &Stop<'_>,
) -> Result<Done<Object>, ActionError> {
    later()
}

/// Takes a stopped medication again from a day on or after it stopped, the history before it kept. A start to come gives
/// way to this one. Gives what its entry had before, for [`put_taking`]
pub fn start(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _given: &str,
) -> Result<Done<Object>, ActionError> {
    later()
}

/// Undoes [`stop`] or [`start`]: the stop, reason, status and times started again as they were, `was` being what that
/// gave. What it lacks is taken away
pub fn put_taking(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _was: &Object,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Sixteen hex digits at random
fn random() -> Result<String, ActionError> {
    let mut bytes = [0; 8];
    getrandom::fill(&mut bytes).map_err(|_| StoreError::Vault(VaultError::NoRandom))?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}
