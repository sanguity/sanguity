//! A lab result shown on another day

use pycompat::json::{Object, Value, py_str, truthy};
use records::calc::units::test_of;
use records::fixes::apply::shift::{day_shift, result_shift, shifted};
use records::keys::marks::{edit_target, shown};
use records::keys::names::unit_key;
use records::labs::points::{self, Field};
use records::labs::same::says;
use records::snapshot::records::{Point, Records, Series};
use store::rows::ProfileId;
use store::rows::people::Role;
use store::rows::records::{edits, edits_of_action, edits_of_target};
use store::sealed::Kept;
use store::tx::Write;

use super::day::refused;
use super::{act, array, check_day, gone, if_read, int, log, of_labs, server_only, text, value_of};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::meds::list::{NO_EDIT, readable, who, wrong};

/// A result to show on another day: one moved before, by its correction, or one as the page shows it
#[derive(Clone, Copy, Default)]
pub struct ResultDay<'a> {
    /// YYYY-MM-DD, the day it is to show on
    pub day: &'a str,
    /// How far that is from its time as it came in, as its viewer sees both: in days, and the minutes of a clock change
    pub days: Option<i64>,
    pub mins: Option<i64>,
    /// The correction that moved it before; what follows isn't asked then
    pub edit: Option<i64>,
    pub import: Option<i64>,
    pub test: Option<&'a str>,
    pub unit: Option<&'a str>,
    pub t: Option<&'a str>,
    pub value: Option<&'a str>,
}

/// The type's name only: it holds a result
impl std::fmt::Debug for ResultDay<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("ResultDay")
    }
}

/// A result: what it is known by, what is kept of it, and its time as it shows now
struct Found {
    key: String,
    was: Object,
    now: String,
}

/// The time a result's point says
fn time_of(point: &Value) -> String {
    let time = match point {
        Value::Array(cells) => cells.first(),
        _ => None,
    };
    time.map(py_str).unwrap_or_default()
}

/// The first result in one of a series' lists that is the one the page shows: as it came in, and as it is now
fn in_list(series: &Series, field: Field, t: &str, value: &str) -> Option<(Value, Value)> {
    let is = |point: &Value| match point {
        Value::Array(cells) if !cells.is_empty() => time_of(point) == t && says(cells, value),
        _ => false,
    };
    let (at, point) = match field {
        // its time is looked at before the whole of it is written out
        Field::Numbers => series.points.iter().enumerate().find_map(|(at, point)| {
            let point = (*point.t == *t).then(|| Point::write(point.clone()))?;
            is(&point).then_some((at, point))
        })?,
        Field::Texts => {
            let mut all = array(series.rest.get("txt")).iter().enumerate();
            let (at, point) = all.find(|(_, point)| is(point))?;
            (at, point.clone())
        }
    };
    Some((points::at(series, at, field)?, point))
}

fn in_records(
    records: Option<&Records>,
    (import, unit): (i64, Option<&str>),
    (test, t, value): (&str, &str, &str),
) -> Result<Found, ActionError> {
    let unit = unit.map(unit_key);
    let of = |series: &&Series| {
        let own = || unit_key(series.unit.as_deref().unwrap_or_default());
        !series.rest.get("watch").is_some_and(truthy)
            && series.rest.get("imp") == Some(&int(import))
            && (*series.name == *test || test_of(series) == test)
            && unit.as_ref().is_none_or(|unit| own() == *unit)
    };
    let labs = records.map_or(&[][..], |records| &records.labs);
    let mut found = labs.iter().filter(of).flat_map(|series| {
        let lists = [Field::Numbers, Field::Texts].into_iter();
        lists.filter_map(move |field| Some((series, in_list(series, field, t, value)?)))
    });
    let Some((series, (came, point))) = found.next() else {
        let words = "That result isn't in these records any more. Reload the page.";
        return Err(Said::new(Kind::Conflict, words).into());
    };
    let value = match &point {
        Value::Array(cells) => shown(cells),
        _ => String::new(),
    };
    Ok(Found {
        key: points::key(series, &came).map_err(|_| ActionError::Unreadable)?,
        was: Object::from([
            ("name", Value::Str(test_of(series))),
            ("t", Value::Str(time_of(&came))),
            ("value", Value::Str(value)),
            ("unit", text(series.unit.as_deref().unwrap_or_default())),
            ("imp", int(import)),
        ]),
        now: time_of(&point),
    })
}

fn came_at(was: &Object) -> Result<&str, ActionError> {
    match was.get("t") {
        Some(Value::Str(t)) => Ok(t),
        _ => Err(ActionError::Unreadable),
    }
}

/// The result a correction moved before
fn moved_before(w: &Write<'_>, p: ProfileId, edit: i64) -> Result<Found, ActionError> {
    let row = readable(edits::get(w, p, edit))?;
    let row = row.filter(|row| row.action == "result_day");
    let row = row.ok_or_else(|| gone(NO_EDIT))?;
    let value = value_of(w, row.value.as_ref())?;
    let Some(Value::Object(was)) = value.get("was") else {
        return Err(ActionError::Unreadable);
    };
    let (days, mins) = result_shift(&value).map_err(refused)?;
    let now = shifted(came_at(was)?, days, mins);
    Ok(Found {
        key: w
            .open(&row.target_key)
            .map_err(|_| ActionError::Unreadable)?,
        was: was.clone(),
        now: now.ok_or(ActionError::Unreadable)?,
    })
}

/// Whether a lab draw's date was fixed too, which would move a result that is back on its own day. It may have been by
/// a correction that can't be read
fn a_draw_is_dated(w: &Write<'_>, p: ProfileId) -> Result<bool, ActionError> {
    for id in edits_of_action(w, p, "date")? {
        let Some(row) = readable(edits::get(w, p, id))? else {
            continue;
        };
        let Some(value) = if_read(value_of(w, row.value.as_ref()))? else {
            return Ok(true);
        };
        if let Some(Value::Object(was)) = value.get("was")
            && matches!(was.get("k"), Some(Value::Str(k)) if of_labs(k))
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// What a result's correction holds: the day it is to show on, how far that is from its time as it came in, in days and
/// minutes, what the result was, and the word it shares with those made at once with it
pub(crate) fn day_value(
    day: &str,
    (days, mins): (i64, i64),
    was: Object,
    batch: Option<&str>,
) -> Object {
    let mut value = Object::from([("day", text(day)), ("days", int(days))]);
    if mins != 0 {
        value.insert("mins", int(mins));
    }
    value.insert("was", Value::Object(was));
    if let Some(batch) = batch {
        value.insert("batch", text(batch));
    }
    value
}

/// Writes a result's correction, a [`day_value`], in place of any other of it. None where the result is as it came in:
/// no correction is left. One that can't be read is not written over. The records' revision is left to the caller
pub(crate) fn put_day(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
    mut value: Object,
) -> Result<Option<i64>, ActionError> {
    let target = edit_target(d.ctx(c).pepper, key);
    let mut first = None;
    for id in edits_of_target(w, p, &target)? {
        let row = readable(edits::get(w, p, id))?;
        let Some(row) = row.filter(|row| row.action == "result_day") else {
            continue;
        };
        let had = value_of(w, row.value.as_ref())?;
        let before = had.get("first").filter(|first| truthy(first)).cloned();
        first = first.or(before).or(Some(int(id)));
        edits::delete(w, p, id)?;
    }
    let mut moves = ["days", "mins"]
        .into_iter()
        .filter_map(|key| value.get(key));
    if !moves.any(truthy) && !a_draw_is_dated(w, p)? {
        return Ok(None);
    }
    // the first of those written in place of each other, which took the result out of its report
    if let Some(first) = first {
        value.insert("first", first);
    }
    let new = edits::New {
        id: None,
        target: &target,
        target_key: &key.to_owned(),
        action: "result_day",
        other: None,
        other_key: None,
        value: Some(&Kept(Value::Object(value))),
        created_by: who(c).0,
        at: c.seconds(),
    };
    Ok(Some(edits::insert(w, p, &new)?))
}

/// Shows one lab result on another day, its time of day kept. None for one moved back to its own day: nothing is left
/// to undo
pub fn move_result(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    sent: &ResultDay<'_>,
) -> Result<Done<Option<i64>>, ActionError> {
    let day = d.see(c, p, Role::Editor, |r| {
        server_only(d)?;
        check_day(d, c, r, p, sent.day)
    })?;
    act(d, c, p, sent.edit.is_none(), |w| {
        let found = match (sent.edit, sent.import, sent.test, sent.t, sent.value) {
            (Some(edit), ..) => moved_before(w, p, edit)?,
            (None, Some(import), Some(test), Some(t), Some(value))
                if !test.is_empty() && !t.is_empty() =>
            {
                let records = d.found(w, c, p)?;
                let records = records.as_ref().map(|records| &**records.records());
                in_records(records, (import, sent.unit), (test, t, value))?
            }
            _ => return Err(wrong("Say which result's date to change.")),
        };
        let was = came_at(&found.was)?;
        let (days, mins) = day_shift(was, &day, sent.days, sent.mins).map_err(refused)?;
        let (days, mins) = (i64::from(days), i64::from(mins));
        if shifted(was, days, mins).ok_or(ActionError::Unreadable)? == found.now {
            return Err(wrong("That result is already on that date."));
        }
        let value = day_value(&day, (days, mins), found.was, None);
        let id = put_day(d, w, c, p, &found.key, value)?;
        w.bump(p)?;
        let mut detail = Object::from([("action", text("result_day"))]);
        match id {
            None => detail.insert("undone", Value::Bool(true)),
            Some(_) => detail.insert("day", text(&day)),
        };
        detail.insert("n", int(1));
        log(d, w, c, p, detail)?;
        Ok(id)
    })
}
