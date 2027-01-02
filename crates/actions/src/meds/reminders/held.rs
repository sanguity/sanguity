//! The profile's schedule lines as they are stored, and its records as the actions on a schedule or a supply need them

use std::sync::Arc;

use pycompat::date::Date;
use pycompat::json::{Object, Value, truthy};
use records::assemble::{Assembled, Mode, Passed, assemble_without};
use records::body::watch::{self, WatchFiles};
use records::meds::list::{Med, current};
use records::meds::schedule::{self, Line};
use records::snapshot::rows::{MedReminderRow, ProfileRow, Rows};
use records::{Edition, LogicError, Table};
use store::error::StoreError;
use store::rows::ProfileId;
use store::rows::entries::{MedReminder, med_reminders};
use store::rows::people::{Role, profiles};
use store::rows::versions;
use store::tx::Read;

use super::LeftOut;
use super::line::{is_day, is_time};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;

pub(super) const TABLE: &str = "med_reminders";
/// The tables one row of which, unreadable, leaves no records at all
const LISTS: [Table; 3] = [Table(TABLE), Table("med_supply"), Table("med_doses")];

/// A schedule line that can be read
pub(super) struct Held {
    pub(super) id: i64,
    /// As it is kept
    pub(super) body: Object,
    /// As the records list it
    pub(super) listed: Object,
    /// Who made it and when, as an export knows a line
    pub(super) made: (i64, String),
    pub(super) made_by: Option<i64>,
    pub(super) on: bool,
    pub(super) changed: Option<i64>,
}

/// A text of a line, None for anything else or an empty one
pub(super) fn said<'a>(line: &'a Object, key: &str) -> Option<&'a str> {
    match line.get(key) {
        Some(Value::Str(text)) if !text.is_empty() => Some(text),
        _ => None,
    }
}

fn items(line: &Object, key: &str) -> Option<Vec<Value>> {
    match line.get(key).filter(|v| truthy(v)) {
        None => Some(Vec::new()),
        Some(Value::Array(items)) => Some(items.clone()),
        Some(_) => None,
    }
}

/// What a line kept of the records when it was last set: read as it is, never guessed at
fn known(value: &Value) -> bool {
    let text = |v: Option<&Value>| matches!(v, Some(Value::Str(_)));
    let may = |v: Option<&Value>| matches!(v, Some(Value::Str(_) | Value::Null));
    let Value::Object(known) = value else {
        return false;
    };
    let one = |t: &Value| {
        matches!(t, Value::Object(t)
            if text(t.get("strength")) && may(t.get("stopped")) && may(t.get("end")))
    };
    text(known.get("latest"))
        && matches!(known.get("taken"), Some(Value::Array(taken)) if taken.iter().all(one))
}

impl Held {
    /// Whether what it gives is known, as the records tell it: its amounts and its clock too, which are listed as none
    /// where they are of another kind
    fn readable(&self) -> bool {
        let line = Line::of(&Value::Object(self.listed.clone()));
        let clock = self.body.get("tz").filter(|tz| truthy(tz));
        line.is_some_and(|line| line.readable())
            && !schedule::lost(&Value::Object(self.body.clone()))
            && clock.is_none_or(|tz| matches!(tz, Value::Str(_)))
    }

    /// Whether all of it that a change is worked out from is of the kinds a form saves. One that isn't is never written
    /// over: what it says isn't known
    pub(super) fn whole(&self) -> bool {
        self.readable() && as_saved(&self.body)
    }
}

/// Whether a line's body is as a form saves it, in what the records don't look at
fn as_saved(body: &Object) -> bool {
    let absent = |key: &str| !body.get(key).is_some_and(truthy);
    let object = |v: &Value| !truthy(v) || matches!(v, Value::Object(_));
    let (Some(times), Some(amounts), Some(days), Some(_)) = (
        items(body, "times"),
        items(body, "amounts"),
        items(body, "days"),
        items(body, "resumed"),
    ) else {
        return false;
    };
    said(body, "med").is_some()
        && absent("asneeded") != times.is_empty()
        && times
            .iter()
            .all(|t| matches!(t, Value::Str(t) if is_time(t)))
        && amounts.iter().all(object)
        && days.iter().all(|d| matches!(d, Value::Str(_)))
        && said(body, "from").is_some_and(is_day)
        && (absent("until") || said(body, "until").is_some_and(is_day))
        && (absent("tz") || said(body, "tz").is_some())
        && body.get("dose").is_none_or(object)
        && (absent("answered") || body.get("answered").is_some_and(known))
}

/// The line of a stored row, or what of it can still be told
pub(super) fn opened(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    row: MedReminder,
) -> Result<Result<Held, LeftOut>, ActionError> {
    let id = row.entry.id;
    let Ok(body) = r.open(&row.entry.body) else {
        return Ok(Err(LeftOut {
            id: Some(id),
            med: None,
        }));
    };
    let med = match &body.0 {
        Value::Object(body) => said(body, "med").map(str::to_owned),
        _ => None,
    };
    let versions = versions::of_row(r, p, TABLE, id)?;
    let changed = row.entry.changed.as_ref();
    let as_read = MedReminderRow {
        id,
        profile_id: p.0,
        body: body.0,
        remind: row.remind,
        created_by: row.entry.made.user,
        created_name: row.entry.made.name.as_str().into(),
        created: row.entry.made.at,
        changed_by: changed.and_then(|by| by.user),
        changed_name: changed.and_then(|by| by.name.as_deref()).map(Into::into),
        changed: changed.and_then(|by| by.at),
        paused: row.paused,
    };
    let rev = |id| versions.of(TABLE, id).unwrap_or_default().to_owned();
    let rows = [as_read];
    let listed = match schedule::listing(&rows, &rev, d.edition) {
        Ok(mut listed) => listed.pop(),
        Err(LogicError::Unreadable(_)) => None,
        Err(error) => return Err(error.into()),
    };
    let [as_read] = rows;
    let (Some(Value::Object(listed)), Value::Object(body)) = (listed, as_read.body) else {
        return Ok(Err(LeftOut { id: Some(id), med }));
    };
    Ok(Ok(Held {
        id,
        body,
        listed,
        made: (row.entry.made.at, row.entry.made.name),
        made_by: row.entry.made.user,
        on: as_read.remind != 0,
        changed: as_read.changed,
    }))
}

/// Every line of the profile that can be listed, oldest first, and those that can't be read, or not whole: one of those
/// may be listed too
pub(super) fn lines(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
) -> Result<(Vec<Held>, Vec<LeftOut>), ActionError> {
    let (mut out, mut left_out) = (Vec::new(), Vec::new());
    for row in med_reminders::of_profile(r, p)? {
        let row = match row {
            Ok(row) => row,
            // a column beside the body holds another kind: which row it is isn't told
            Err(StoreError::Body { .. }) => {
                left_out.push(LeftOut {
                    id: None,
                    med: None,
                });
                continue;
            }
            Err(error) => return Err(error.into()),
        };
        match opened(d, r, p, row)? {
            Ok(held) => {
                if !held.readable() {
                    left_out.push(LeftOut {
                        id: Some(held.id),
                        med: said(&held.body, "med").map(str::to_owned),
                    });
                }
                out.push(held);
            }
            Err(left) => left_out.push(left),
        }
    }
    Ok((out, left_out))
}

/// The lines of the profile that can't be read, or not whole
pub(crate) fn left_out(d: &Desk, r: &Read<'_>, p: ProfileId) -> Result<Vec<LeftOut>, ActionError> {
    Ok(lines(d, r, p)?.1)
}

/// One line; None where the profile has none of that id, `Unreadable` where it can't be read
pub(super) fn one(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    id: i64,
) -> Result<Option<Held>, ActionError> {
    let row = match med_reminders::get(r, p, id) {
        Ok(None) => return Ok(None),
        Ok(Some(row)) => row,
        Err(StoreError::Body { .. }) => return Err(ActionError::Unreadable),
        Err(error) => return Err(error.into()),
    };
    let held = opened(d, r, p, row)?;
    held.map(Some).map_err(|_| ActionError::Unreadable)
}

/// The profile's records. Where there are none because one of the lines, supply settings or typed doses can't be read,
/// they are put together without it, so that it doesn't silence the others
pub(crate) fn records(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Option<Arc<Assembled>>, ActionError> {
    match d.records(c, p) {
        Err(ActionError::Logic(LogicError::Unreadable(table))) if LISTS.contains(&table) => {}
        other => return other,
    }
    let Some(mut rows) = d.see(c, p, Role::Viewer, |r| d.rows(r, c, p))? else {
        return Ok(None);
    };
    let read = |body: &Value| matches!(body, Value::Object(_));
    // what the counts of a supply, and the summary, say of them
    let mut without = Passed::default();
    rows.med_reminders.retain(|row| {
        let read = read(&row.body);
        // a paused one gives none
        if !read && row.paused == 0 {
            without.lines.push((row.id, None));
        }
        read
    });
    rows.med_supply.retain(|row| {
        let read = read(&row.body);
        if !read {
            without.supply.push(row.id);
        }
        read
    });
    rows.med_doses.retain(|row| {
        let read = read(&row.body);
        if !read {
            without.doses.push(row.id);
        }
        read
    });
    let bodies = rows.take_bodies()?;
    // no version of these is ever sent: what is listed for a page is read of the rows themselves
    let rev = |_: Table, _| String::new();
    let made = assemble_without(bodies, &rows, &d.ctx(c), Mode::Shown, &rev, without)?;
    Ok(made.map(Arc::new))
}

/// The profile's medication of this key, and whether it is current on `today`
pub(crate) fn medication<'a>(
    records: Option<&'a Assembled>,
    key: &str,
    today: Date,
) -> Option<(&'a Med, bool)> {
    let meds = records.map_or(&[][..], Assembled::medications);
    // the later of two of one key, as only a damaged row makes
    let med = meds
        .iter()
        .rev()
        .find(|m| !key.is_empty() && m.key == key)?;
    Some((med, current(med, today)))
}

/// The watch summary that the phone's doses are in, null where there is none; and whether something of it can't be read:
/// then it is as if the phone hadn't sent that
pub(crate) fn watch(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<(Value, bool), ActionError> {
    let ctx = d.ctx(c);
    d.see(c, p, Role::Viewer, |r| {
        let rows = match d.edition {
            // of a server's rows it reads the profile's own alone
            Edition::Server => profiles::get(r, p)?.map(|row| Rows {
                profiles: vec![ProfileRow {
                    id: p.0,
                    name: "".into(),
                    created: row.created,
                    linked_build: row.linked_build,
                    build_mtime: None,
                    watch_file: row.watch_file.map(Into::into),
                    records_rev: row.records_rev,
                    settings_seeded: row.settings_seeded,
                    uid: None,
                }],
                ..Rows::default()
            }),
            Edition::Phone => d.rows(r, c, p)?,
        };
        let Some(rows) = rows else {
            return Ok((Value::Null, false));
        };
        let files = d.files(r, p)?;
        let of = WatchFiles {
            files: &files,
            may_clear: false,
            others: &[],
        };
        Ok(match watch::load(&of, &rows, &ctx) {
            Ok(watch) => (
                watch.summary.map_or(Value::Null, Value::Object),
                watch.lacks || watch.doses,
            ),
            Err(_) => (Value::Null, true), // weakened: said to the caller, who logs it
        })
    })
}
