//! An export's doses put back, held on a phone against its person's clock (0.4.2's `export.restore`)

use std::collections::{HashMap, VecDeque};

use pycompat::date::{Date, DateTime};
use pycompat::json::{Object, Value};
use pycompat::text::first;
use pycompat::zone::Zone;
use records::meds::doses::WINDOW;
use store::rows::entries::med_doses;
use store::sealed::Kept;
use store::tx::Write;

use super::rules::{Brought, slot_of};
use crate::done::ActionError;
use crate::gate;
use crate::imports::back::Back;
use crate::meds::list::readable;

/// What becomes of an export's dose held against the person's clock
#[derive(PartialEq)]
enum Held {
    AsItIs,
    /// It is later than now
    Ahead,
    /// It is for a time of the schedule hours ahead: one taken comes without the time, beside the schedule, and one
    /// skipped, None, doesn't come
    Beside(Option<Object>),
}

fn said<'a>(body: &'a Object, key: &str) -> &'a str {
    match body.get(key) {
        Some(Value::Str(said)) => said,
        _ => "",
    }
}

/// The minutes from the calendar's start of a day and a time of it
fn minute(day: &str, time: &str) -> Option<i64> {
    Some(Date::parse(day)?.ordinal() * 1440 + slot_of(time)?)
}

/// `until`, a time on `zone`'s clock, on the clock the dose was logged by, where the two differ then. `phone_zones.there`
fn there(body: &Object, until: &str, zone: &Zone) -> Option<String> {
    let logged_by = Zone::named(said(body, "tz"))?;
    let wall = |instant: &DateTime, zone: &Zone| {
        zone.local(instant).map(|there| DateTime {
            offset: None,
            ..there
        })
    };
    let at = logged_by.instant(&DateTime::parse(said(body, "t"))?, false);
    if wall(&at, &logged_by)? == wall(&at, zone)? {
        return None;
    }
    // of an hour that comes twice the later, so that none that was taken is left out
    let now = zone.instant(&DateTime::parse(until)?, true);
    let now = wall(&now, &logged_by)?;
    let day = now.date.isoformat();
    Some(format!("{day}T{:02}:{:02}", now.hour, now.minute))
}

/// `med_log.ahead`, then `med_log.beside`
fn held_against(body: &Object, until: &str, zone: &Zone) -> Held {
    let now = there(body, until, zone).unwrap_or_else(|| until.to_owned());
    if said(body, "t") > now.as_str() {
        return Held::Ahead;
    }
    let slot = said(body, "slot");
    if slot.is_empty() {
        return Held::AsItIs;
    }
    let at = minute(first(said(body, "t"), 10), slot);
    let now = minute(first(&now, 10), now.get(11..).unwrap_or_default());
    // one whose day or time can't be told from now's is left as it is
    if at.zip(now).is_none_or(|(at, now)| at <= now + WINDOW) {
        return Held::AsItIs;
    }
    if said(body, "status") == "skipped" {
        return Held::Beside(None);
    }
    let mut beside = body.clone();
    beside.insert("slot", Value::Null);
    beside.insert("asneeded", Value::Bool(true));
    Held::Beside(Some(beside))
}

/// Puts back an export's doses, in the load's own transaction, whose revision and line are the load's. One made by the
/// same person at the same moment as one of the profile's is here already, whatever was changed in either since
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    doses: &[Brought],
) -> Result<(), ActionError> {
    let mut made: HashMap<(i64, String), VecDeque<i64>> = HashMap::new();
    for row in med_doses::of_profile(w, b.p)? {
        let row = readable(row)?;
        let who = (row.made.at, row.made.name);
        made.entry(who).or_default().push_back(row.id);
    }
    let until = b.until.as_deref();
    let zone = match until {
        Some(_) => gate::person_zone(w, b.c)?,
        None => b.c.zone.clone(),
    };
    for dose in doses {
        let here = dose
            .at
            .and_then(|at| made.get_mut(&(at, dose.by.clone()))?.pop_front());
        if here.is_some() {
            b.counts.add("here", 1);
            continue;
        }
        let held = until.map_or(Held::AsItIs, |until| held_against(&dose.body, until, &zone));
        let body = match held {
            Held::AsItIs => dose.body.clone(),
            Held::Ahead => {
                b.counts.add("dosesAhead", 1);
                continue;
            }
            Held::Beside(beside) => {
                b.counts.add("dosesFar", 1);
                let Some(beside) = beside else { continue };
                b.counts.add("dosesBeside", 1);
                beside
            }
        };
        let new = med_doses::New {
            id: None,
            body: &Kept(Value::Object(body)),
            created_by: None,
            created_name: &dose.by,
            created: dose.at.unwrap_or_else(|| b.c.seconds()),
            changed_by: None,
            changed_name: dose.changed_by.as_deref(),
            changed: dose.changed,
        };
        med_doses::insert(w, b.p, &new)?;
        b.counts.add("doses", 1);
    }
    Ok(())
}

#[cfg(test)]
#[path = "../../../tests/unit/doses_back.rs"]
mod tests;
