//! The person's own medications and their changes to the records': `listing`, `apply`, `again` and `with_entries` of
//! `server/medications.py`

use std::collections::{BTreeSet, HashMap};

use pycompat::json::{Int, Value};
use pycompat::text::lower;

use super::layout::{At, Work, history, known, lead_of, longest, over_on};
use super::listing::{stopped, truthy};
use super::{Extra, HiddenMed, Listed, Med, Meds, Span};
use crate::error::{LogicError, Table};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::MedEntryRow;

/// The fields of an entry, as the form has them
const FIELDS: [&str; 10] = [
    "name",
    "strength",
    "dose",
    "route",
    "start",
    "stop",
    "status",
    "prescriber",
    "note",
    "reason",
];
/// An entry that can't be read stops the list: passed over, a stop of the person's would go unsaid
const UNREAD: LogicError = LogicError::Unreadable(Table("med_entries"));

/// An entry of the person's own, or their change to a medication of the records, as the profile lists it: `{id, key,
/// own, each field it has, hidden?, again?, marked?, by, at, changed, changed_by, rev}`
#[derive(Clone)]
pub struct MedEntry(pub Map);

/// The type's name only: it holds what a person typed
impl std::fmt::Debug for MedEntry {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("MedEntry")
    }
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// The text at `key`: none where there is no key, "" where what is there holds nothing
pub(super) fn field<'a>(row: &'a Map, key: &str) -> Result<Option<&'a str>, LogicError> {
    match row.get(key) {
        None => Ok(None),
        Some(Value::Str(s)) => Ok(Some(s)),
        Some(v) if !truthy(v) => Ok(Some("")),
        Some(_) => Err(UNREAD),
    }
}

/// [`field`], "" where there is no key
pub(super) fn held_text<'a>(row: &'a Map, key: &str) -> Result<&'a str, LogicError> {
    Ok(field(row, key)?.unwrap_or_default())
}

/// The periods it was started again in, none where nothing is held
pub(super) fn periods_of(row: &Map) -> Result<Vec<&Map>, LogicError> {
    match row.get("again") {
        Some(Value::Array(periods)) => periods
            .iter()
            .map(|a| match a {
                Value::Object(a) => Ok(a),
                _ => Err(UNREAD),
            })
            .collect(),
        Some(v) if truthy(v) => Err(UNREAD),
        _ => Ok(Vec::new()),
    }
}

/// The day a period starts on
pub(super) fn period_from(a: &Map) -> Result<&str, LogicError> {
    match a.get("from") {
        Some(Value::Str(from)) => Ok(from),
        _ => Err(UNREAD),
    }
}

/// Started again's periods as 0.3.7 and before could keep them, overlapping, each now over by the day the next begins.
/// What isn't such a list stays as it is. `in_order`.
pub fn in_order(v: &Value) -> Value {
    let Value::Array(items) = v else {
        return v.clone();
    };
    let period = |a: &Value| {
        let Value::Object(a) = a else { return None };
        let from = match a.get("from") {
            Some(Value::Str(from)) => from.clone(),
            _ => return None,
        };
        let to = match a.get("to") {
            Some(Value::Str(to)) => to.clone(),
            Some(v) if truthy(v) => return None,
            _ => String::new(),
        };
        (to.is_empty() || to >= from).then(|| (from, to, a.clone()))
    };
    let Some(periods) = items.iter().map(period).collect::<Option<Vec<_>>>() else {
        return v.clone();
    };
    let mut out: Vec<(String, String, Map)> = Vec::new();
    for (mut from, to, mut a) in periods {
        if let Some((last_from, last_to, last)) = out.last_mut()
            && last_to.is_empty()
        {
            // (no day of its own: an end made up here would stop what's taken)
            if from <= *last_from {
                out.pop();
            } else {
                last_to.clone_from(&from);
                last.insert("to", text(&from));
            }
        }
        if let Some((_, last_to, _)) = out.last()
            && from < *last_to
        {
            if !to.is_empty() && to <= *last_to {
                continue;
            }
            from.clone_from(last_to);
            a.insert("from", text(&from));
        }
        out.push((from, to, a));
    }
    Value::Array(out.into_iter().map(|(.., a)| Value::Object(a)).collect())
}

/// The profile's entries and changes, in the rows' order. `rev` gives a row's version by its number.
pub fn entries(
    rows: &[MedEntryRow],
    rev: &dyn Fn(i64) -> String,
) -> Result<Vec<MedEntry>, LogicError> {
    let int = |n: i64| Value::Int(Int::Small(n));
    let entry = |r: &MedEntryRow| {
        let Value::Object(body) = &r.body else {
            return Err(UNREAD);
        };
        let held = |key: &str| body.get(key).filter(|v| truthy(v));
        let mut map = Map::new();
        map.insert("id", int(r.id));
        map.insert("key", body.get("key").cloned().unwrap_or(Value::Null));
        map.insert("own", Value::Bool(held("own").is_some()));
        for key in FIELDS {
            if let Some(value) = body.get(key) {
                map.insert(key, value.clone());
            }
        }
        if held("hidden").is_some() {
            map.insert("hidden", Value::Bool(true));
        }
        if let Some(again) = held("again").map(in_order).filter(truthy) {
            map.insert("again", again);
        }
        if let Some(marked) = held("marked") {
            map.insert("marked", marked.clone());
        }
        map.insert("by", text(&r.created_name));
        map.insert("at", int(r.created));
        map.insert("changed", r.changed.map_or(Value::Null, int));
        let by = r.changed_name.as_deref().map_or(Value::Null, text);
        map.insert("changed_by", by);
        map.insert("rev", Value::Str(rev(r.id)));
        Ok(MedEntry(map))
    };
    rows.iter().map(entry).collect()
}

/// The records' medications with the profile's own added and its changes applied: `assembled`
pub fn list(records: &Records, entries: &[MedEntry], ctx: &Ctx<'_>) -> Result<Meds, LogicError> {
    let at = At {
        today: ctx.today.isoformat(),
        edition: ctx.edition,
    };
    let mut work = Work::default();
    let meds = history(records, &at, &BTreeSet::new(), &mut work)?;
    let rows: Vec<&Map> = entries.iter().map(|e| &e.0).collect();
    with_entries(meds, &rows, &at.today, &mut work)
}

/// What the records say of a medication, as the fields an entry of one's own has: what Edit starts from
pub fn listed(med: &Med) -> Map {
    let last = super::lead(&med.spans);
    let said = |of: fn(&Span) -> Option<&str>| last.and_then(of).unwrap_or_default();
    let start = match med.spans.first() {
        Some(first) => Some(first.from.as_str()),
        None => med.start.as_deref(),
    };
    let mut map = Map::new();
    for (key, value) in [
        ("name", med.name.as_str()),
        ("strength", ""),
        ("dose", said(|s| Some(&s.dose))),
        ("route", ""),
        ("start", start.unwrap_or_default()),
        ("stop", med.stop.as_deref().unwrap_or_default()),
        ("status", said(|s| Some(&s.status))),
        ("prescriber", said(|s| s.prescriber.as_deref())),
        ("note", ""),
        ("reason", ""),
    ] {
        map.insert(key, text(value));
    }
    map
}

/// Whether a stop to come given with this status is one until which it's taken: not where the status says it isn't
/// taken already (On hold, Completed)
pub(super) fn planned(status: &str) -> bool {
    !stopped(status) || lower(status) == "stopped"
}

fn some(s: &str) -> Option<String> {
    Some(s.to_owned()).filter(|s| !s.is_empty())
}

impl Span {
    fn set_reason(&mut self, reason: &str) {
        self.reason = Some(reason.to_owned());
        self.give(Extra::Reason);
    }

    /// Stopped by the person, on `day` (`given`), or on no day they gave: current until then only if it was. `_end`.
    fn end(&mut self, day: &str, reason: &str, given: bool) {
        let given = given && !self.till().is_empty();
        self.drop_key(Extra::Still);
        self.drop_key(Extra::Until);
        let to = day.max(&self.from).to_owned();
        self.to = Some(to.clone());
        self.open = false;
        self.stopped = true;
        "Stopped".clone_into(&mut self.status);
        if !reason.is_empty() {
            self.set_reason(reason);
        }
        if given {
            self.set_until(to);
        }
    }
}

/// A span made of an entry's fields: `_span`
fn span_of(row: &Map, start: &str, title: String) -> Result<Span, LogicError> {
    let (stop, status) = (held_text(row, "stop")?, held_text(row, "status")?);
    let is_stopped = !stop.is_empty() || stopped(status);
    let to = some(stop).or_else(|| is_stopped.then(|| start.to_owned()));
    let mut span = Span {
        from: start.to_owned(),
        open: to.is_none(),
        stopped: is_stopped,
        dose: held_text(row, "dose")?.to_owned(),
        title,
        status: status.to_owned(),
        prescriber: some(held_text(row, "prescriber")?),
        to: to.clone(),
        ..Span::default()
    };
    if !stop.is_empty()
        && planned(status)
        && let Some(to) = to
    {
        span.set_until(to);
    }
    let reason = held_text(row, "reason")?;
    if is_stopped && !reason.is_empty() {
        span.set_reason(reason);
    }
    Ok(span)
}

fn joined(name: &str, strength: &str) -> String {
    let parts: Vec<&str> = [name, strength]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect();
    parts.join(" ")
}

/// A medication of the person's own
fn own_med(row: &Map) -> Result<Med, LogicError> {
    let (name, start) = (held_text(row, "name")?, held_text(row, "start")?);
    let span = span_of(row, start, joined(name, held_text(row, "strength")?))?;
    Ok(Med {
        name: name.to_owned(),
        key: held_text(row, "key")?.to_owned(),
        start: Some(start.to_owned()),
        stop: span.to.clone().filter(|_| span.stopped),
        spans: vec![span],
        own: Some(row.clone()),
        route: some(held_text(row, "route")?),
        note: some(held_text(row, "note")?),
        ..Med::default()
    })
}

/// The listing a stop was made on: the latest span starting on or before its day (the first when none does), the latest
/// without one; where that one stops, the one current the longest. `_stopped_on`.
fn stopped_on(spans: &[Span], day: &str, work: &mut Work) -> Result<Option<usize>, LogicError> {
    let every: Vec<usize> = (0..spans.len()).collect();
    let lead = lead_of(spans, &every);
    if day.is_empty() {
        return Ok(lead);
    }
    let on: Vec<usize> = every
        .into_iter()
        .filter(|&i| spans.get(i).is_some_and(|s| s.from.as_str() <= day))
        .collect();
    Ok(if on.len() == spans.len() {
        lead
    } else if on.is_empty() {
        Some(0)
    } else {
        longest(spans, &on, work)?
    })
}

fn earliest(med: &Med) -> Option<String> {
    let spans = med.spans.iter().map(|s| &s.from);
    spans.chain(med.fills.iter().map(|f| &f.t)).min().cloned()
}

/// A change's fields over a records' medication: its latest listing takes the strength, dose and prescriber (a pull
/// keeps them); the one it stopped on the stop, status and reason; its first the start. A listing the records date after
/// the stop keeps what they say: prescribed again, a new time it's taken, not stopped on its day. `apply`.
fn apply(med: &mut Med, row: &Map, today: &str, work: &mut Work) -> Result<(), LogicError> {
    // every field given is read, so that none is half applied
    for key in FIELDS {
        field(row, key)?;
    }
    let ch = |key: &str| field(row, key);
    let was = listed(med);
    med.listed = Some(Box::new(Listed {
        fields: was.clone(),
        spans: med.spans.clone(),
    }));
    med.change = Some(row.clone());
    if let Some(name) = row.get("name") {
        let Value::Str(name) = name else {
            return Err(UNREAD);
        };
        med.name.clone_from(name);
    }
    let start = held_text(row, "start")?;
    let first_day = some(start).or_else(|| med.start.clone().filter(|s| !s.is_empty()));
    let says = ["strength", "dose", "start", "stop", "status"]
        .iter()
        .any(|k| row.contains_key(k));
    if med.spans.is_empty()
        && says
        && let Some(day) = first_day
    {
        // fills alone: a span of its own
        let span = span_of(&Map::new(), &day, med.name.clone())?;
        med.spans.push(span);
    }
    if !med.spans.is_empty() {
        over_spans(med, row, &was, today, work)?;
    }
    if let Some(route) = ch("route")?.filter(|s| !s.is_empty()) {
        med.route = Some(route.to_owned());
    }
    if let Some(note) = ch("note")?.filter(|s| !s.is_empty()) {
        med.note = Some(note.to_owned());
    }
    Ok(())
}

/// [`apply`] to a medication's spans
fn over_spans(
    med: &mut Med,
    row: &Map,
    was: &Map,
    today: &str,
    work: &mut Work,
) -> Result<(), LogicError> {
    let every: Vec<usize> = (0..med.spans.len()).collect();
    let stop_given = held_text(row, "stop")?;
    let (Some(last), Some(at)) = (
        lead_of(&med.spans, &every),
        stopped_on(&med.spans, stop_given, work)?,
    ) else {
        return Ok(());
    };
    if row.contains_key("name") || row.contains_key("strength") {
        // each listed together with it is of that strength
        let together = med.spans.get(last).and_then(|s| s.together);
        let title = joined(&med.name, held_text(row, "strength")?);
        for (i, s) in med.spans.iter_mut().enumerate() {
            if i == last || together.is_some() && s.together == together {
                s.said = Some(std::mem::replace(&mut s.title, title.clone()));
                s.give(Extra::Said);
            }
        }
    }
    if let Some(s) = med.spans.get_mut(last) {
        if let Some(dose) = field(row, "dose")? {
            dose.clone_into(&mut s.dose);
        }
        if let Some(prescriber) = field(row, "prescriber")? {
            s.prescriber = some(prescriber);
        }
    }
    let reason = held_text(row, "reason")?;
    if let Some(s) = med.spans.get_mut(at)
        && let Some(status) = field(row, "status")?
    {
        status.clone_into(&mut s.status);
    }
    if row.contains_key("dose")
        && let Some(s) = med.spans.get_mut(last)
    {
        // (the person's words stand for all of the records')
        s.drop_key(Extra::Together);
    }
    if !reason.is_empty()
        && let Some(s) = med.spans.get_mut(at)
    {
        s.set_reason(reason);
    }
    let start = held_text(row, "start")?;
    if !start.is_empty()
        && let Some(first) = med.spans.first_mut()
    {
        first.from = match first.to.as_deref() {
            Some(to) if !to.is_empty() => start.min(to).to_owned(),
            _ => start.to_owned(),
        };
    }
    let stop = match field(row, "stop")? {
        Some(stop) => stop,
        None => held_text(was, "stop")?,
    };
    let title = med.spans.get(last).map(|s| s.title.clone());
    let mut known_by = last;
    let status = held_text(row, "status")?;
    if !stop_given.is_empty() {
        known_by = stop_on(&mut med.spans, at, stop_given, reason, today, work)?;
    } else if stopped(status) {
        // marked stopped, whatever end the records give: in every strength (no day given: none ends after the one it's
        // known by)
        let mut ends = vec![at];
        ends.extend(
            every
                .iter()
                .copied()
                .filter(|&i| i != at && med.spans.get(i).is_some_and(|s| !s.till().is_empty())),
        );
        for i in ends {
            let day = |s: &Span| s.to.clone().filter(|to| !to.is_empty());
            let own = med.spans.get(i).map(|s| day(s).unwrap_or(s.from.clone()));
            let last = med.spans.get(at).map(|s| day(s).unwrap_or(s.from.clone()));
            if let (Some(own), Some(last), Some(s)) = (own, last, med.spans.get_mut(i)) {
                s.end(&own.min(last), "", false);
            }
        }
        if let Some(s) = med.spans.get_mut(at) {
            status.clone_into(&mut s.status);
        }
    } else if stop.is_empty() && (row.contains_key("stop") || !status.is_empty()) {
        // its stop taken away, or a status that isn't one: taken still
        let next = med.spans.get(at + 1).map(|s| s.from.clone());
        if let Some(s) = med.spans.get_mut(at) {
            s.open = next.is_none();
            s.stopped = false;
            if next.as_ref().is_some_and(|n| !n.is_empty()) {
                s.give(Extra::Still);
            }
            s.to = next;
            s.drop_key(Extra::Until);
        }
    }
    med.start = earliest(med);
    known(med, known_by, title.as_deref(), today);
    Ok(())
}

/// The person's stop on `day`, made on the span at `at`: in every strength current then. Gives the span the medication
/// is known by.
fn stop_on(
    spans: &mut [Span],
    at: usize,
    day: &str,
    reason: &str,
    today: &str,
    work: &mut Work,
) -> Result<usize, LogicError> {
    let more: Vec<usize> = spans
        .iter()
        .enumerate()
        .filter(|&(i, s)| {
            let until = match s.till() {
                "" if s.stopped => "",
                "" => s.to.as_deref().unwrap_or_default(),
                till => till,
            };
            i != at && s.from.as_str() <= day && day < until
        })
        .map(|(i, _)| i)
        .collect();
    let later: Vec<usize> = spans
        .iter()
        .enumerate()
        .filter(|(_, s)| {
            // (one that only says it's stopped, or on hold: not taken again)
            let only_said =
                s.stopped && s.till().is_empty() && over_on(s, today) <= s.from.as_str();
            s.from.as_str() > day && !s.unlisted() && !only_said
        })
        .map(|(i, _)| i)
        .collect();
    let known_by = longest(spans, &later, work)?.unwrap_or(at);
    let mut is_planned = false;
    if let Some(s) = spans.get_mut(at) {
        let to = day.max(&s.from).to_owned();
        s.open = false;
        s.stopped = true;
        s.drop_key(Extra::Still);
        s.drop_key(Extra::Until);
        s.to = Some(to.clone());
        is_planned = planned(&s.status);
        if is_planned {
            s.set_until(to);
        } else {
            // (the day the person gave stands)
            s.seen = Some(to);
            s.give(Extra::Seen);
        }
    }
    for i in more {
        if let Some(s) = spans.get_mut(i) {
            s.end(day, reason, is_planned);
        }
    }
    if !is_planned {
        // (nor is one taken still whose own end comes before that day: on hold is every strength's)
        for (i, s) in spans.iter_mut().enumerate() {
            let till = s.till().to_owned();
            if i != at && s.from.as_str() <= day && today < till.as_str() && till.as_str() <= day {
                s.end(&till, reason, false);
            }
        }
    }
    Ok(known_by)
}

/// A medication with the periods it was started again in after it stopped, each a span in its place, its stop the latest
/// span's. A listing of the records that starts within a period is taken in it: it ends where the period ends, and one
/// starting on the period's first day stands for it, but not a stop that was there already when it was started again.
/// One that starts before it and is taken still ends there too. `again`.
fn again(med: &mut Med, row: &Map, today: &str, work: &mut Work) -> Result<(), LogicError> {
    let periods = periods_of(row)?;
    let every: Vec<usize> = (0..med.spans.len()).collect();
    let Some(last) = lead_of(&med.spans, &every) else {
        return Ok(());
    };
    if periods.is_empty() {
        return Ok(());
    }
    let title = med.spans.get(last).map(|s| s.title.clone());
    if let Some(stop) = med.stop.clone().filter(|s| !s.is_empty()) {
        // (one the records have as stopped, or on hold, with a later end: not a time it was taken after the stop)
        for s in &mut med.spans {
            if s.till().is_empty() && s.to.as_ref().is_some_and(|to| *to > stop) {
                s.to = Some(stop.clone().max(s.from.clone()));
            }
        }
    }
    for a in periods {
        period(med, a, work)?;
    }
    let listed: Vec<usize> = med
        .spans
        .iter()
        .enumerate()
        .filter(|(_, s)| !s.unlisted())
        .map(|(i, _)| i)
        .collect();
    // (your own words, before one the records stopped listing)
    if let Some(s) = longest(&med.spans, &listed, work)? {
        known(med, s, title.as_deref(), today);
    }
    Ok(())
}

/// One period of [`again`]
fn period(med: &mut Med, a: &Map, work: &mut Work) -> Result<(), LogicError> {
    let from = period_from(a)?;
    let to = held_text(a, "to")?;
    let reason = held_text(a, "reason")?;
    let listed = |s: &Span| !s.again() && !s.unlisted();
    let inside: Vec<usize> = med
        .spans
        .iter()
        .enumerate()
        .filter(|(_, s)| {
            listed(s) && s.from.as_str() >= from && (to.is_empty() || s.from.as_str() <= to)
        })
        .map(|(i, _)| i)
        .collect();
    let anew = a.get("anew") == Some(&Value::Bool(true));
    let stands = inside.iter().any(|&i| {
        med.spans
            .get(i)
            .is_some_and(|s| s.from == from && (!anew || s.till() > from))
    });
    if !to.is_empty() {
        // the longest of those inside, asked again only once one of them was ended
        let mut longest_inside = None;
        for &i in &inside {
            let Some(s) = med.spans.get(i) else { continue };
            let past = s.to.as_deref().is_none_or(|end| end > to) || s.till() > to;
            if past || {
                if longest_inside.is_none() {
                    longest_inside = longest(&med.spans, &inside, work)?;
                }
                longest_inside == Some(i)
            } {
                if let Some(s) = med.spans.get_mut(i) {
                    s.end(to, reason, true);
                }
                longest_inside = None;
            }
        }
        // (one listed before the period, taken still: stopped then too)
        for s in &mut med.spans {
            if listed(s) && s.from.as_str() < from && s.till() > to {
                s.end(to, reason, true);
            }
        }
    }
    if stands {
        return Ok(());
    }
    let place = med.spans.iter().position(|s| s.from.as_str() > from);
    let place = place.unwrap_or(med.spans.len());
    let earlier: Vec<usize> = (0..place).collect();
    // (the listing it was known by then)
    let before = longest(&med.spans, &earlier, work)?.unwrap_or(0);
    let before = med.spans.get(before);
    let title = before.map(|s| s.title.clone()).filter(|t| !t.is_empty());
    let said = before
        .and_then(|s| s.said.clone())
        .filter(|s| !s.is_empty());
    let mut span = Span {
        from: from.to_owned(),
        to: some(to),
        open: to.is_empty(),
        stopped: !to.is_empty(),
        dose: before.map(|s| s.dose.clone()).unwrap_or_default(),
        title: title.unwrap_or_else(|| med.name.clone()),
        said_early: said.is_some(),
        said,
        status: if to.is_empty() { "" } else { "Stopped" }.to_owned(),
        prescriber: before.and_then(|s| s.prescriber.clone()),
        ..Span::default()
    };
    span.give(Extra::Again);
    if !to.is_empty() {
        span.set_until(to.to_owned());
        if !reason.is_empty() {
            span.set_reason(reason);
        }
    }
    med.spans.insert(place, span);
    Ok(())
}

/// Whether a medication isn't taken now by the person's own word (On hold or Completed, not a planned stop), whatever
/// stop day they gave. `held`.
fn held(med: &Med) -> Result<bool, LogicError> {
    let empty = Map::new();
    let said = med.own.as_ref().or(med.change.as_ref()).unwrap_or(&empty);
    let on_word =
        super::lead(&med.spans).is_some_and(|known| known.stopped && known.till().is_empty());
    if !on_word {
        return Ok(false);
    }
    let stop = held_text(said, "stop")?;
    Ok(if stop.is_empty() {
        stopped(held_text(said, "status")?)
    } else {
        med.stop.as_deref() == Some(stop)
    })
}

/// The records' medications with the profile's own entries added and its changes applied, sorted by name, and those
/// hidden: `with_entries`
pub(super) fn with_entries(
    meds: Vec<Med>,
    rows: &[&Map],
    today: &str,
    work: &mut Work,
) -> Result<Meds, LogicError> {
    let by_key: HashMap<String, usize> = meds
        .iter()
        .enumerate()
        .map(|(i, m)| (m.key.clone(), i))
        .collect();
    // each with whether it is hidden
    let mut all: Vec<(Med, bool)> = meds.into_iter().map(|m| (m, false)).collect();
    let mut hidden = Vec::new();
    for &row in rows {
        if row.get("own").is_some_and(truthy) {
            let mut med = own_med(row)?;
            again(&mut med, row, today, work)?;
            all.push((med, false));
            continue;
        }
        let place = match row.get("key") {
            Some(Value::Str(key)) => by_key.get(key),
            _ => None,
        };
        let Some((med, gone)) = place.and_then(|&i| all.get_mut(i)) else {
            continue;
        };
        apply(med, row, today, work)?;
        again(med, row, today, work)?;
        if row.get("hidden").is_some_and(truthy) {
            if *gone {
                return Err(UNREAD);
            }
            *gone = true;
            let Some(Value::Int(Int::Small(id))) = row.get("id") else {
                return Err(UNREAD);
            };
            hidden.push(HiddenMed {
                key: med.key.clone(),
                name: med.name.clone(),
                id: *id,
                start: med.start.clone(),
                stop: med.stop.clone(),
            });
        }
    }
    let mut medications = Vec::with_capacity(all.len());
    for (mut med, gone) in all {
        if !gone {
            med.held = held(&med)?;
            medications.push(med);
        }
    }
    medications.sort_by_cached_key(|m| (lower(&m.name), m.key.clone()));
    hidden.sort_by_cached_key(|h| lower(&h.name));
    Ok(Meds {
        medications,
        hidden,
    })
}
