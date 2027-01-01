//! The medications as they were on a day: `as_on`, `_taken_before` and `_put_where_typed` of `server/medications.py`

use std::collections::{BTreeMap, BTreeSet, HashMap};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Value};
use pycompat::zone::Zone;

use super::entries::{held_text, period_from, periods_of, planned, with_entries};
use super::layout::{At, Work, history, known, lead_of};
use super::listing::{day_of, given_end, plain, said, stopped, truthy};
use super::{Med, Meds, NO_END, Span, lead};
use crate::error::LogicError;
use crate::import::clinical::last_listed;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records};

/// The day an instant, in seconds since 1970, falls on in the zone; none where there is no such day
fn day_at(seconds: i64, zone: &Zone) -> Option<String> {
    let within = seconds.rem_euclid(86_400);
    let utc = DateTime {
        date: Date::from_ordinal(719_163 + seconds.div_euclid(86_400))?,
        hour: u8::try_from(within / 3600).ok()?,
        minute: u8::try_from(within / 60 % 60).ok()?,
        second: u8::try_from(within % 60).ok()?,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Some(zone.local(&utc)?.date.isoformat())
}

/// `{a record's id: (the day it's from, its medication's key where that's a Started again's)}`: the first record of each
/// medication the person says they took by `day` while its records all came since
fn taken_before(
    has: &[&Med],
    day: &str,
) -> Result<BTreeMap<i64, (String, Option<String>)>, LogicError> {
    let mut out = BTreeMap::new();
    for med in has {
        let spans = med.listed.as_ref().map_or(&[][..], |l| l.spans.as_slice());
        let froms = spans.iter().map(|s| &s.from);
        let first = froms.chain(med.fills.iter().map(|f| &f.t)).min();
        if first.is_none_or(|first| first.as_str() <= day) {
            continue;
        }
        let Some(row) = &med.change else { continue };
        let mut words = vec![(held_text(row, "start")?, None)];
        for a in periods_of(row)? {
            words.push((period_from(a)?, Some(med.key.clone())));
        }
        let Some((t, key)) = words.into_iter().find(|&(t, _)| !t.is_empty() && t <= day) else {
            continue;
        };
        let id = match spans.first() {
            Some(span) => span.ids.first().copied(),
            None => med.fills.first().map(|f| f.id),
        };
        if let Some(id) = id {
            out.insert(id, (t.to_owned(), key));
        }
    }
    Ok(out)
}

fn shares(span: &Span, ids: &BTreeSet<i64>) -> bool {
    span.ids.iter().any(|id| ids.contains(id))
}

/// A medication of the day known by the listing its change (`now`: the medication as it is today) goes on. Gives whether
/// there is one.
fn put_where_typed(
    med: &mut Med,
    now: &Med,
    day: Date,
    today: &str,
    zone: &Zone,
) -> Result<bool, LogicError> {
    let on = day.isoformat();
    let Some(was) = now.listed.as_ref().filter(|l| !l.spans.is_empty()) else {
        return Ok(true);
    };
    let at = now.change.as_ref().and_then(|row| {
        let stamp = row.get("changed").filter(|v| truthy(v));
        match stamp.or_else(|| row.get("at")) {
            Some(Value::Int(Int::Small(at))) if *at != 0 => Some(*at),
            _ => None,
        }
    });
    // (saved by then: on the one it was known by)
    if on.as_str() < today
        && at
            .and_then(|at| day_at(at, zone))
            .is_some_and(|saved| saved <= on)
    {
        return Ok(true);
    }
    let ids: BTreeSet<i64> = lead(&was.spans)
        .map(|s| s.ids.iter().copied().collect())
        .unwrap_or_default();
    let Some(s) = med.spans.iter().rposition(|s| shares(s, &ids)) else {
        return Ok(false);
    };
    let every: Vec<usize> = (0..med.spans.len()).collect();
    if lead_of(&med.spans, &every) != Some(s) && med.spans.get(s).is_some_and(|x| x.runs(day)) {
        known(med, s, None, today);
    }
    Ok(lead_of(&med.spans, &every) == Some(s))
}

/// The records as they were on `day`: the events dated by then and what their details said then, the ids of those that
/// give an end after it, and the end after it each course was given from the start
struct Then {
    records: Records,
    left_out: BTreeSet<String>,
    ahead: BTreeMap<i64, String>,
}

fn records_then(
    records: &Records,
    early: &BTreeMap<i64, (String, Option<String>)>,
    day: &str,
    ctx: &Ctx<'_>,
) -> Then {
    let today = ctx.today.isoformat();
    let mut kept: Vec<(Event, Map)> = Vec::new();
    let (mut left_out, mut ahead) = (BTreeSet::new(), BTreeMap::new());
    // {a source: the days of its visits}, whose lists have a medicine or not
    let mut visits: HashMap<String, Vec<String>> = HashMap::new();
    for event in &records.events {
        let visit = matches!(&*event.kind, "visit" | "stay");
        if !visit && !matches!(&*event.kind, "med" | "rx") {
            continue;
        }
        let id = event.id.to_string();
        let held = match records.details.get(&id) {
            Some(Value::Object(detail)) => Some(detail),
            _ => None,
        };
        let t = day_of(&plain(event.get("t").as_deref()));
        if visit {
            let end = day_of(&plain(event.get("end").as_deref()));
            visits
                .entry(said(held.and_then(|d| d.get("src"))))
                .or_default()
                .push(end.or_else(|| t.clone()).unwrap_or_default());
            continue;
        }
        let since = t.as_deref().unwrap_or(NO_END) > day;
        let first = early.get(&event.id);
        if since && first.is_none() {
            continue;
        }
        let mut event = event.clone();
        let mut detail = held.cloned().unwrap_or_else(Map::new);
        if let Some((from, _)) = first.filter(|_| since) {
            event.t = Some(from.as_str().into());
            event.rest.insert("t", Value::Null);
        }
        let end =
            given_end(Some(&detail), &event, ctx.edition).and_then(|v| day_of(&plain(Some(&v))));
        let status = said(detail.get("status"));
        if since || end.as_deref().unwrap_or_default() > day {
            if !since
                && !stopped(&status)
                && let Some(end) = &end
            {
                ahead.insert(event.id, end.clone());
            }
            if end.is_some() {
                left_out.insert(id);
            }
            event.rest.insert("end", Value::Null);
            detail.insert("end", Value::Null);
            detail.insert("stop", Value::Null);
            // (a status that says it stopped already, that end still to come, holds from its record's day)
            if stopped(&status) && (since || end.is_some_and(|end| end <= today)) {
                detail.insert("status", Value::Str(String::new()));
            }
        }
        kept.push((event, detail));
    }
    let mut details = Map::new();
    let mut events = Vec::with_capacity(kept.len());
    for (event, mut detail) in kept {
        let status = plain(detail.get("status"));
        if let Some(gone) = last_listed(&status) {
            let after = visits.get(&said(detail.get("src")));
            let next = after
                .into_iter()
                .flatten()
                .filter(|t| t.as_str() > gone)
                .min();
            // (the list without it came since)
            if next.map_or(gone, |next| next.as_str().max(gone)) > day {
                detail.insert("status", Value::Str(String::new()));
            }
        }
        details.insert(event.id.to_string(), Value::Object(detail));
        events.push(event);
    }
    Then {
        records: Records {
            events,
            details,
            ..Records::default()
        },
        left_out,
        ahead,
    }
}

/// A change or an own entry as it stood on `day`
fn row_then(
    row: &Map,
    day: &str,
    today: &str,
    first_again: bool,
    elsewhere: bool,
) -> Result<(Map, bool), LogicError> {
    let mut row = row.clone();
    let mut on_hold = false;
    // (not taken already: so on `day`, its stop not said)
    if held_text(&row, "stop")? > day.max(today) && !planned(held_text(&row, "status")?) {
        row.insert("stop", Value::Str(day.to_owned()));
        on_hold = true;
    }
    if held_text(&row, "stop")? > day {
        row.remove("stop");
        row.remove("reason");
        if row.contains_key("status") && stopped(held_text(&row, "status")?) {
            row.remove("status");
        }
    }
    let mut periods = Vec::new();
    for a in periods_of(&row)? {
        if period_from(a)? > day {
            continue;
        }
        let mut a = a.clone();
        if held_text(&a, "to")? > day {
            a.insert("to", Value::Str(String::new()));
            a.insert("reason", Value::Str(String::new()));
        }
        periods.push(a);
    }
    // (its record stands for the first time it was taken again; the stop before was another's)
    let back = (first_again && !periods.is_empty()).then(|| periods.remove(0));
    let periods = periods.into_iter().map(Value::Object).collect();
    row.insert("again", Value::Array(periods));
    if let Some(back) = back {
        for key in ["stop", "reason", "status"] {
            row.remove(key);
        }
        let to = held_text(&back, "to")?;
        if !to.is_empty() {
            row.insert("stop", Value::Str(to.to_owned()));
            row.insert("status", Value::Str("Stopped".to_owned()));
            let reason = held_text(&back, "reason")?;
            row.insert("reason", Value::Str(reason.to_owned()));
        }
    }
    // (for another listing: what it says of the dose and status isn't this one's)
    if elsewhere {
        for key in ["strength", "dose", "prescriber"] {
            row.remove(key);
        }
        if held_text(&row, "stop")?.is_empty() {
            row.remove("status");
        }
    }
    Ok((row, on_hold))
}

/// The medications of `meds` as they were on `day`, laid out anew from the listings dated by then, so each strength is as
/// it was: its status, its end, what it's listed beside. An end, a stop or a last listing after that day hasn't
/// happened. One the person says they took by then is listed though its records all came since. A change saved by that
/// day (in `zone`) is where the app had it then; one saved since, where it is now, if that listing was current then, else
/// only its name, start and stop are used. `as_on`.
pub fn as_known(
    records: &Records,
    meds: &Meds,
    day: Date,
    zone: &Zone,
    ctx: &Ctx<'_>,
) -> Result<Meds, LogicError> {
    let on = day.isoformat();
    let at = At {
        today: ctx.today.isoformat(),
        edition: ctx.edition,
    };
    let has: Vec<&Med> = meds
        .medications
        .iter()
        .filter(|m| !m.key.is_empty())
        .collect();
    let by_key: HashMap<&str, &Med> = has.iter().map(|&m| (m.key.as_str(), m)).collect();
    let early = taken_before(&has, &on)?;
    let then = records_then(records, &early, &on, ctx);
    let mut work = Work::default();
    let mut found = history(&then.records, &at, &then.left_out, &mut work)?;
    found.retain(|m| by_key.contains_key(m.key.as_str()));
    // (each known by the listing that led on `day`, when those ends were known: a course beside the strength that goes on
    // doesn't)
    if !then.ahead.is_empty() {
        let mut known_ends = then.records.clone();
        for event in &mut known_ends.events {
            if let Some(end) = then.ahead.get(&event.id) {
                event.rest.insert("end", Value::Str(end.clone()));
            }
        }
        // (a list of its own)
        let ended = history(&known_ends, &at, &BTreeSet::new(), &mut Work::default())?;
        let led: HashMap<String, BTreeSet<i64>> = ended
            .into_iter()
            .filter_map(|m| {
                let ids = lead(&m.spans)?.ids.iter().copied().collect();
                Some((m.key, ids))
            })
            .collect();
        for med in &mut found {
            let Some(ids) = led.get(&med.key) else {
                continue;
            };
            let every: Vec<usize> = (0..med.spans.len()).collect();
            if let Some(s) = med.spans.iter().position(|s| shares(s, ids))
                && lead_of(&med.spans, &every) != Some(s)
            {
                known(med, s, None, &at.today);
            }
        }
    }
    let mut elsewhere = BTreeSet::new();
    for med in &mut found {
        if let Some(&now) = by_key.get(med.key.as_str())
            && !put_where_typed(med, now, day, &at.today, zone)?
        {
            elsewhere.insert(med.key.clone());
        }
    }
    let again_first: BTreeSet<&str> = early.values().filter_map(|(_, k)| k.as_deref()).collect();
    let (mut rows, mut on_hold) = (Vec::new(), BTreeSet::new());
    for med in &has {
        let Some(row) = med.own.as_ref().or(med.change.as_ref()) else {
            continue;
        };
        let key = med.key.as_str();
        let (row, held) = row_then(
            row,
            &on,
            &at.today,
            again_first.contains(key),
            elsewhere.contains(key),
        )?;
        if held {
            on_hold.insert(key);
        }
        rows.push(row);
    }
    let rows: Vec<&Map> = rows.iter().collect();
    let mut out = with_entries(found, &rows, &at.today, &mut work)?.medications;
    for med in &mut out {
        if on_hold.contains(med.key.as_str()) {
            med.stop = None;
        }
    }
    out.retain(|m| m.spans.first().is_some_and(|s| s.from <= on));
    Ok(Meds {
        medications: out,
        hidden: Vec::new(),
    })
}
