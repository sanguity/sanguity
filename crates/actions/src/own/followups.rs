//! Follow-ups: what a person was told to do, each with a day or none

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::text::{decimal, first, join_words};
use records::costs::appeals::{days_on, months_on};
use records::docs::links::own_reference;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::entries::followups as rows;
use store::rows::people::Role;
use store::sealed::Kept;
use store::tx::Write;

use super::back::{Back, IdKind};
use super::{
    Checked, Days, Here, Part, Removed, Stamps, WITHIN, act, at, day, int, keep_choices, links,
    links_within, log, longer, object, parts, readable, refused, same_version, text, unlink,
    unstamped, warm, who, with_choices, wrong,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind};
use crate::gate;

const TABLE: &str = "followups";
const TEXT_MOST: usize = 300;
const TITLE_MOST: usize = 200;
const N_MOST: i64 = 600;
const COUNTS_FROM: &str = "date it counts from";

const NO_FOLLOWUP: &str = "No such follow-up.";

/// Whether these are the words "in 3 months", as they are kept beside the day they gave
fn says_in(words: &str) -> bool {
    let Some((n, unit)) = words
        .strip_prefix("in ")
        .and_then(|rest| rest.split_once(' '))
    else {
        return false;
    };
    (1..=3).contains(&n.chars().count())
        && n.chars().all(|c| decimal(c).is_some())
        && matches!(
            unit.strip_suffix('s').unwrap_or(unit),
            "day" | "week" | "month"
        )
}

/// The body to keep of the fields given (`followups.check`). `today`: the person's, which "in N weeks" counts from
/// where nothing else is said; `was`: the body before, whose "in N" words stay while its day does; `now`: when it is
/// done, where it wasn't
fn check(f: &Object, today: Date, was: Option<&Object>, now: i64, taken: Days) -> Checked<Object> {
    let words = match at(f, "text") {
        Value::Str(words) => join_words(words),
        _ => String::new(),
    };
    if words.is_empty() {
        return Err("Say what the follow-up is.".to_owned());
    }
    if longer(&words, TEXT_MOST) {
        return Err(format!(
            "The follow-up is too long (at most {TEXT_MOST} characters)."
        ));
    }
    let done = truthy(at(f, "done"));
    let mut body = Object::from([("text", Value::Str(words)), ("done", Value::Bool(done))]);
    for key in ["show", "show_others"] {
        if let Some(choice) = f.get(key).filter(|choice| **choice != Value::Null) {
            body.insert(key, Value::Bool(truthy(choice)));
        }
    }
    let about = about(at(f, "about"))?;
    let seen = about.as_ref().and_then(|(_, day)| *day);
    if let Some((about, _)) = about {
        body.insert("about", Value::Object(about));
    }
    let n = at(f, "in_n");
    if !matches!(n, Value::Null) && !matches!(n, Value::Str(n) if n.is_empty()) {
        let (due, said, from) = counted(f, n, seen.unwrap_or(today), taken)?;
        body.insert("due", Value::Str(due.isoformat()));
        body.insert("said", Value::Str(said));
        body.insert("from", Value::Str(from.isoformat()));
    } else {
        // one kept before a day past the calendar was refused stays while it isn't changed
        let same = was.is_some_and(|was| at(was, "due") == at(f, "due"));
        let taken = if same { Days::Any } else { taken };
        if let Some(due) = day(at(f, "due"), "date", taken)? {
            let due = Value::Str(due.isoformat());
            let said = was.filter(|was| *at(was, "due") == due && truthy(at(was, "said")));
            let said = said.unwrap_or(f);
            body.insert("due", due);
            if let Value::Str(words) = at(said, "said")
                && says_in(words)
                && day(at(said, "from"), COUNTS_FROM, Days::Any)?.is_some()
            {
                body.insert("said", text(words));
                body.insert("from", at(said, "from").clone());
            }
        }
    }
    if done {
        let before = was.filter(|was| truthy(at(was, "done")));
        let at = before.map_or_else(|| int(now), |was| at(was, "done_at").clone());
        body.insert("done_at", at);
    }
    Ok(body)
}

/// The record it is about as it is kept, by its title and day too, so that it still reads once that is gone; none where
/// none is given
fn about(given: &Value) -> Checked<Option<(Object, Option<Date>)>> {
    if !truthy(given) {
        return Ok(None);
    }
    let unlike = || "That isn't a record to link it to.".to_owned();
    let Value::Object(given) = given else {
        return Err(unlike());
    };
    let title = match at(given, "title") {
        Value::Str(title) => join_words(title),
        other if !truthy(other) => String::new(),
        _ => return Err(unlike()),
    };
    let mut kept = Object::from([("title", text(first(&title, TITLE_MOST)))]);
    if let id @ Value::Int(_) = at(given, "id") {
        kept.insert("id", id.clone());
    }
    let t = Some(at(given, "t")).filter(|t| truthy(t)).map(py_str);
    let t = Value::Str(first(&t.unwrap_or_default(), 10).to_owned());
    let t = day(&t, "record's date", Days::Any)?;
    if let Some(t) = t {
        kept.insert("t", Value::Str(t.isoformat()));
    }
    Ok(Some((kept, t)))
}

/// The day "in N weeks" gives, its words, and the day it counts from: the one given, or `else_from`
fn counted(f: &Object, n: &Value, else_from: Date, taken: Days) -> Checked<(Date, String, Date)> {
    let unit = match at(f, "in_unit") {
        Value::Str(unit) => unit.as_str(),
        _ => "",
    };
    let (n, one) = match (n, unit.strip_suffix('s')) {
        (Value::Int(Int::Small(n)), Some(one @ ("day" | "week" | "month")))
            if (1..=N_MOST).contains(n) =>
        {
            (*n, one)
        }
        _ => {
            return Err(format!(
                "Say how long from the visit as 1 to {N_MOST} days, weeks or months."
            ));
        }
    };
    let from = day(at(f, "from"), COUNTS_FROM, taken)?.unwrap_or(else_from);
    let due = match one {
        "month" => months_on(from, n),
        "week" => days_on(from, n * 7),
        _ => days_on(from, n),
    };
    if !taken.take(from) || !taken.take(due) {
        return Err(format!(
            "The date it counts from, and the date it gives, must be {WITHIN}."
        ));
    }
    let unit = if n == 1 { one } else { unit };
    Ok((due, format!("in {n} {unit}"), from))
}

/// A follow-up's body as it is listed
fn get(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Object, ActionError> {
    let row = readable(rows::get(w, p, id))?;
    let row = row.ok_or_else(|| refused(Kind::Gone, NO_FOLLOWUP))?;
    let body = object(w, &row.body)?;
    Ok(with_choices(&row, body))
}

/// Writes a follow-up's body in place of `was`, and the line that says whether it was marked done or not
fn save(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    (mut body, was): (Object, &Object),
) -> Result<(), ActionError> {
    let (now, before) = (truthy(at(&body, "done")), truthy(at(was, "done")));
    let did = match (now, before) {
        (true, false) => "done",
        (false, true) => "undone",
        _ => "change",
    };
    keep_choices(w, c, p, &mut body, Some(was))?;
    let (by, name) = who(c);
    let body = Kept(Value::Object(body));
    let changes = [
        rows::Change::Body(&body),
        rows::Change::ChangedBy(by),
        rows::Change::ChangedName(Some(name)),
        rows::Change::Changed(Some(c.seconds())),
    ];
    rows::update(w, p, id, &changes)?;
    w.bump(p)?;
    log(d, w, c, p, Action::Followup, did)
}

/// Adds a follow-up, or puts back one that was removed with the documents it was linked to. `fields` are the form's,
/// as they are sent, and what [`remove`] gave
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
    links: &[String],
) -> Result<Done<i64>, ActionError> {
    let today = d.see(c, p, Role::Editor, |r| gate::today(r, c))?;
    links_within(links)?;
    let body = check(fields, today, None, c.seconds(), Days::Typed).map_err(wrong)?;
    if !links.is_empty() {
        warm(d, c, p);
    }
    act(d, c, p, |w| {
        let mut body = body;
        let documents = links::linked_documents(d, w, c, p, links)?;
        keep_choices(w, c, p, &mut body, None)?;
        let (by, name) = who(c);
        let new = rows::New {
            id: None,
            body: &Kept(Value::Object(body)),
            created_by: by,
            created_name: name,
            created: c.seconds(),
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        let id = rows::insert(w, p, &new)?;
        w.bump(p)?;
        links::relink(d, w, c, p, &own_reference("followup", &int(id)), documents)?;
        log(d, w, c, p, Action::Followup, "add")?;
        Ok(id)
    })
}

/// Replaces a follow-up's fields, all of them. `was`: the version the page showed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let before = get(w, p, id)?;
        same_version(w, p, TABLE, id, was)?;
        let today = gate::today(w, c)?;
        let body = check(fields, today, Some(&before), c.seconds(), Days::Typed);
        save(d, w, c, p, id, (body.map_err(wrong)?, &before))
    })
}

/// Marks a follow-up done, or not. It asks no version: nothing else of it is changed
pub fn mark(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    done: bool,
) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let before = get(w, p, id)?;
        let mut fields = before.clone();
        fields.insert("done", Value::Bool(done));
        let today = gate::today(w, c)?;
        let body = check(&fields, today, Some(&before), c.seconds(), Days::Typed);
        save(d, w, c, p, id, (body.map_err(wrong)?, &before))
    })
}

/// Removes a follow-up, and its links to documents with it
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Removed>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    warm(d, c, p);
    act(d, c, p, |w| {
        let was = get(w, p, id)?;
        let reference = own_reference("followup", &int(id));
        let linked = links::links_of(d, w, c, p, &reference)?;
        let links = links::documents_of(d, w, c, p, &reference, &linked)?;
        rows::delete(w, p, id)?;
        w.bump(p)?;
        unlink(w, p, &linked)?;
        log(d, w, c, p, Action::Followup, "delete")?;
        Ok(Removed { was, links })
    })
}

/// A follow-up an export lists, as it is kept: its record by its title and day alone, as the records loaded with it have
/// numbers of their own
fn from_export(x: &Value, today: Date, now: i64) -> Checked<Object> {
    let Value::Object(x) = x else {
        return Err("it isn't an object".to_owned());
    };
    let of = |given: &Object, keys: &[&'static str]| -> Object {
        let keys = keys.iter().map(|&key| (key, at(given, key).clone()));
        keys.collect()
    };
    let mut fields = of(x, &["text", "due", "said", "from", "show", "done"]);
    if let Value::Object(about) = at(x, "about")
        && !about.is_empty()
    {
        fields.insert("about", Value::Object(of(about, &["title", "t"])));
    }
    let mut body = check(&fields, today, None, now, Days::Any)?;
    if truthy(at(&body, "done"))
        && let when @ Value::Int(_) = at(x, "done_at")
    {
        body.insert("done_at", when.clone());
    }
    Ok(body)
}

/// The follow-ups of an export's data, each as it is kept. Needs no database: for an upload before its review too
pub(crate) fn check_back<'a>(c: &Call<'_>, data: &'a Object) -> Result<Vec<Part<'a>>, ActionError> {
    let today = c.day_in(c.zone);
    parts(data, "followups", "follow-up", |x| {
        from_export(x, today, c.seconds())
    })
}

/// Puts back an export's follow-ups
pub(crate) fn load_back(
    w: &Write<'_>,
    back: &mut Back<'_>,
    given: &[Part<'_>],
) -> Result<(), ActionError> {
    let p = back.p;
    let held = back.d.rows_of(w, p, &[TABLE])?;
    let moment_untold = unstamped(&held, TABLE);
    let had = held.followups.iter();
    let mut here = Here::of(had.map(|row| (row.created, &*row.created_name, row.id)));
    for part in given {
        let stamps = Stamps::of(part.given);
        if let Some(row) = here.take(&stamps) {
            back.ids.mapped(IdKind::Followup, part.given, row);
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
            created_by: None,
            created_name: &stamps.by,
            created: stamps.made(back.c.seconds()),
            changed_by: None,
            changed_name: stamps.changed_by.as_deref(),
            changed: stamps.changed,
        };
        let row = rows::insert(w, p, &new)?;
        back.ids.mapped(IdKind::Followup, part.given, row);
        back.counts.add("followups", 1);
    }
    Ok(())
}
