//! Records requests

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::text::{join_words, strip};
use pycompat::zone::Zone;
use records::docs::links::own_reference;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::entries::{RecordsRequest, records_requests as rows};
use store::rows::people::Role;
use store::rows::records::imports;
use store::sealed::Kept;
use store::tx::Write;

use super::back::{Back, IdKind};
use super::{
    Checked, Days, Here, Part, Removed, Stamps, act, at, day, instant, int, keep_choices, links,
    links_within, log, longer, object, parts, readable, refused, same_version, text, unlink,
    unstamped, warm, who, with_choices, wrong,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind};
use crate::gate;

const TABLE: &str = "records_requests";
const RULES: [&str; 3] = ["hipaa", "gdpr", "other"];
const HOW: [&str; 5] = ["portal", "email", "fax", "post", "in person"];
const STATUS: [&str; 4] = ["waiting", "extended", "received", "closed"];
const FORMATS: [&str; 5] = ["fhir", "ccda", "pdf", "any", "paper"];
const DAYS_MOST: i64 = 365;

const NO_REQUEST: &str = "No such records request.";

/// One of `words`, the first of them as given or else `unsaid`, or the refusal
fn one_of<'a>(given: &'a Value, unsaid: &'a str, words: &[&str], why: &str) -> Checked<&'a str> {
    let given = match given {
        given if !truthy(given) => unsaid,
        Value::Str(given) => given,
        _ => return Err(why.to_owned()),
    };
    match given.is_empty() || words.contains(&given) {
        true => Ok(given),
        false => Err(why.to_owned()),
    }
}

/// A text on one line, or as it was typed where `lines`
fn line(given: &Value, most: usize, what: &str, lines: bool) -> Checked<String> {
    let given = match given {
        Value::Null => return Ok(String::new()),
        Value::Str(given) => given,
        _ => return Err(format!("The {what} must be text.")),
    };
    let kept = match lines {
        true => strip(given).to_owned(),
        false => join_words(given),
    };
    match longer(&kept, most) {
        true => Err(format!(
            "The {what} is too long (at most {most} characters)."
        )),
        false => Ok(kept),
    }
}

/// A number of days, none where nothing is given
fn days(given: &Value, what: &str, least: i64) -> Checked<Option<i64>> {
    match given {
        Value::Null => Ok(None),
        Value::Str(given) if given.is_empty() => Ok(None),
        Value::Int(Int::Small(n)) if (least..=DAYS_MOST).contains(n) => Ok(Some(*n)),
        _ => Err(format!(
            "Give the {what} as a whole number of days, {least} to {DAYS_MOST}."
        )),
    }
}

/// The body to keep of the fields given (`rec_requests.check`). `today`: the day it was sent where none is given
fn check(f: &Object, today: Date, taken: Days) -> Checked<Object> {
    let to = line(at(f, "to"), 200, "name of who it went to", false)?;
    if to.is_empty() {
        return Err("Say who the request went to.".to_owned());
    }
    let rule = one_of(
        at(f, "rule"),
        "hipaa",
        &RULES,
        "Pick the rule: US HIPAA, UK/EU GDPR or your own.",
    )?;
    let status = one_of(
        at(f, "status"),
        "waiting",
        &STATUS,
        "The status is one of waiting, extended, received or closed.",
    )?;
    let how = one_of(
        at(f, "how"),
        "",
        &HOW,
        "How it was sent is one of: portal, email, fax, post, in person.",
    )?;
    let format = one_of(
        at(f, "format"),
        "any",
        &FORMATS,
        "The format is one of FHIR, C-CDA, PDF, any electronic copy, or paper.",
    )?;
    let sent = day(at(f, "sent"), "day it was sent", taken)?.unwrap_or(today);
    let extended = truthy(at(f, "extended")) || status == "extended";
    let mut body = Object::from([
        ("to", Value::Str(to)),
        ("rule", text(rule)),
        ("status", text(status)),
        ("how", text(how)),
        ("format", text(format)),
        ("sent", Value::Str(sent.isoformat())),
        ("extended", Value::Bool(extended)),
    ]);
    for (key, most, what) in [
        ("name", 200, "name"),
        ("kinds", 300, "kinds of records"),
        ("note", 2000, "note"),
    ] {
        body.insert(
            key,
            Value::Str(line(at(f, key), most, what, key == "note")?),
        );
    }
    for key in ["show", "show_others"] {
        if let Some(choice) = f.get(key).filter(|choice| **choice != Value::Null) {
            body.insert(key, Value::Bool(truthy(choice)));
        }
    }
    if rule == "other" {
        let Some(own) = days(at(f, "days"), "number of days", 1)? else {
            return Err("Give the number of days of your own rule.".to_owned());
        };
        let more = days(at(f, "ext_days"), "extension", 0)?.unwrap_or(0);
        if extended && more == 0 {
            return Err(
                "Give the extension's number of days, or leave the extension unused.".to_owned(),
            );
        }
        body.insert("days", int(own));
        body.insert("ext_days", int(more));
    }
    let from = day(at(f, "from"), "first day of the records wanted", taken)?;
    let until = day(at(f, "until"), "last day of the records wanted", taken)?;
    if let (Some(from), Some(until)) = (from, until)
        && until.ordinal() < from.ordinal()
    {
        return Err("The records' last day is before their first.".to_owned());
    }
    let received = day(at(f, "received"), "day they arrived", taken)?;
    for (key, day) in [("from", from), ("until", until), ("received", received)] {
        if let Some(day) = day {
            body.insert(key, Value::Str(day.isoformat()));
        }
    }
    Ok(body)
}

/// The request's row and its body as it is listed
fn get(w: &Write<'_>, p: ProfileId, id: i64) -> Result<(RecordsRequest, Object), ActionError> {
    let row = readable(rows::get(w, p, id))?;
    let row = row.ok_or_else(|| refused(Kind::Gone, NO_REQUEST))?;
    let body = object(w, &row.entry.body)?;
    let body = with_choices(&row.entry, body);
    Ok((row, body))
}

/// Writes a request's body, and its import where `import` says so
fn save(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    body: Object,
    import: Option<Option<i64>>,
) -> Result<(), ActionError> {
    let (by, name) = who(c);
    let body = Kept(Value::Object(body));
    let mut changes = vec![
        rows::Change::Body(&body),
        rows::Change::ChangedBy(by),
        rows::Change::ChangedName(Some(name)),
        rows::Change::Changed(Some(c.seconds())),
    ];
    changes.extend(import.map(rows::Change::ImportId));
    rows::update(w, p, id, &changes)?;
    w.bump(p)?;
    Ok(())
}

/// Adds a request, or puts back one that was removed with the documents it was linked to. `fields` are the form's, as
/// they are sent, and what [`remove`] gave
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
    links: &[String],
) -> Result<Done<i64>, ActionError> {
    let today = d.see(c, p, Role::Editor, |r| gate::today(r, c))?;
    links_within(links)?;
    let mut body = Some(check(fields, today, Days::Typed).map_err(wrong)?);
    if !links.is_empty() {
        warm(d, c, p);
    }
    act(d, c, p, |w| {
        let mut body = body.take().unwrap_or_default();
        let documents = links::linked_documents(d, w, c, p, links)?;
        keep_choices(w, c, p, &mut body, None)?;
        let (by, name) = who(c);
        let new = rows::New {
            id: None,
            body: &Kept(Value::Object(body)),
            import_id: None,
            created_by: by,
            created_name: name,
            created: c.seconds(),
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        let id = rows::insert(w, p, &new)?;
        w.bump(p)?;
        links::relink(d, w, c, p, &own_reference("request", &int(id)), documents)?;
        log(d, w, c, p, Action::Request, "add")?;
        Ok(id)
    })
}

/// Replaces a request's fields, all of them. `was`: the version the page showed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let today = d.see(c, p, Role::Editor, |r| gate::today(r, c))?;
    let mut body = Some(check(fields, today, Days::Typed).map_err(wrong)?);
    act(d, c, p, |w| {
        let (_, before) = get(w, p, id)?;
        same_version(w, p, TABLE, id, was)?;
        let mut body = body.take().unwrap_or_default();
        keep_choices(w, c, p, &mut body, Some(&before))?;
        save(w, c, p, id, body, None)?;
        log(d, w, c, p, Action::Request, "change")
    })
}

/// Links a request to the import that brought its records, or to none. Linked, one still waited for is received, on the
/// import's day where it has no day of its own
pub fn link(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    import: Option<i64>,
) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let (_, mut body) = get(w, p, id)?;
        if let Some(import) = import {
            let row = readable(imports::get(w, p, import))?;
            let row = row.ok_or_else(|| refused(Kind::Gone, "No such import in this profile."))?;
            if matches!(at(&body, "status"), Value::Str(s) if s == "waiting" || s == "extended") {
                body.insert("status", text("received"));
            }
            if !body.contains_key("received") {
                let came = instant(row.at).ok_or(ActionError::Unreadable)?;
                let zone = gate::saved_zone(w, c)?.unwrap_or_else(Zone::utc);
                let came = zone.local(&came).unwrap_or(came);
                body.insert("received", Value::Str(came.date.isoformat()));
            }
        }
        save(w, c, p, id, body, Some(import))?;
        let done = if import.is_some() { "link" } else { "unlink" };
        log(d, w, c, p, Action::Request, done)
    })
}

/// Removes a request, and its links to documents with it
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Removed>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    warm(d, c, p);
    act(d, c, p, |w| {
        let (_, was) = get(w, p, id)?;
        let reference = own_reference("request", &int(id));
        let linked = links::links_of(d, w, c, p, &reference)?;
        let links = links::documents_of(d, w, c, p, &reference, &linked)?;
        rows::delete(w, p, id)?;
        w.bump(p)?;
        unlink(w, p, &linked)?;
        log(d, w, c, p, Action::Request, "delete")?;
        Ok(Removed { was, links })
    })
}

/// A request an export lists, as it is kept
fn from_export(x: &Value, today: Date) -> Checked<Object> {
    let Value::Object(x) = x else {
        return Err("it isn't an object".to_owned());
    };
    if !truthy(at(x, "sent")) {
        return Err("it doesn't say when it was sent".to_owned());
    }
    check(x, today, Days::Any)
}

/// The requests of an export's data, each as it is kept. Needs no database: for an upload before its review too
pub(crate) fn check_back<'a>(c: &Call<'_>, data: &'a Object) -> Result<Vec<Part<'a>>, ActionError> {
    let today = c.day_in(c.zone);
    parts(data, "requests", "records request", |x| {
        from_export(x, today)
    })
}

/// Puts back an export's requests, without their imports, which are another install's
pub(crate) fn load_back(
    w: &Write<'_>,
    back: &mut Back<'_>,
    given: &[Part<'_>],
) -> Result<(), ActionError> {
    let p = back.p;
    let held = back.d.rows_of(w, p, &[TABLE])?;
    let moment_untold = unstamped(&held, TABLE);
    let had = held.records_requests.iter();
    let mut here = Here::of(had.map(|row| (row.created, &*row.created_name, row.id)));
    for part in given {
        let stamps = Stamps::of(part.given);
        if let Some(row) = here.take(&stamps) {
            back.ids.mapped(IdKind::Request, part.given, row);
            back.counts.add("here", 1);
            continue;
        }
        if stamps.at.is_some() && moment_untold {
            back.counts.add("here", 1);
            continue;
        }
        let new = rows::New {
            id: None,
            body: &Kept(Value::Object(part.body.clone())),
            import_id: None,
            created_by: None,
            created_name: &stamps.by,
            created: stamps.made(back.c.seconds()),
            changed_by: None,
            changed_name: stamps.changed_by.as_deref(),
            changed: stamps.changed,
        };
        let row = rows::insert(w, p, &new)?;
        back.ids.mapped(IdKind::Request, part.given, row);
        back.counts.add("requests", 1);
    }
    Ok(())
}
