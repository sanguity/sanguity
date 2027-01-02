//! What the records and the person's own entries put in a feed on a day: appointments, expected labs, follow-ups,
//! records requests and appeals

use std::cell::OnceCell;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value};
use pycompat::text::{decimal, first, strip};
use pycompat::zone::Zone;

use super::{CALENDAR_END, LAST_DAY, LeftOut, ident, items, object, said_of, text_of, truthy};
use crate::costs::appeals;
use crate::error::{LogicError, Table};
use crate::labs::map;
use crate::own::followups::words_for;
use crate::own::requests;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Records;
use crate::snapshot::rows::Rows;

/// Draws of a panel before a rhythm is guessed
const DRAWS_MIN: usize = 4;
/// Days: a rhythm from three weeks to about a year
const GAPS: std::ops::RangeInclusive<i64> = 21..=400;
/// Appointments further ahead than this are left out
const AHEAD_DAYS: i64 = 400;

/// Whether a record's time has Z or a four-digit offset, so that it is an instant. `_aware`.
fn aware(t: &str) -> bool {
    let timed = t.chars().count() > 10 && matches!(t.chars().nth(10), Some('T' | ' '));
    if !timed {
        return false;
    }
    if t.ends_with(['Z', 'z']) {
        return true;
    }
    let mut back = t.chars().rev();
    let two = |back: &mut std::iter::Rev<std::str::Chars<'_>>| {
        (0..2).all(|_| back.next().and_then(decimal).is_some())
    };
    if !two(&mut back) {
        return false;
    }
    let mut colon = back.clone();
    if colon.next() == Some(':') {
        back = colon;
    }
    two(&mut back) && matches!(back.next(), Some('+' | '-'))
}

/// An appointment of an import's upcoming items
pub(super) struct Appointment {
    pub(super) day: Date,
    /// None: a day with no time
    pub(super) at: Option<DateTime>,
    pub(super) ident: String,
    pub(super) title: String,
    pub(super) place: String,
    pub(super) who: String,
    pub(super) source: String,
}

/// The day and time of a record's "t", its day the one it falls on in `zone` where it is an instant. `_when`.
fn when_of(t: &str, zone: Option<&Zone>, server: &Zone) -> Option<(Date, Option<DateTime>)> {
    let mut day = Date::parse(first(t, 10))?;
    let iso = t.replace(' ', "T").replace(['z', 'Z'], "+00:00");
    let parsed = DateTime::parse(&iso);
    let instant = aware(t);
    if let (Some(zone), Some(time), true) = (zone, parsed, instant) {
        let time = match time.offset {
            Some(_) => time,
            None => server.instant(&time, false),
        };
        day = zone.local(&time).map_or(day, |local| local.date);
    }
    let timed = t.chars().count() > 10 && matches!(t.chars().nth(10), Some('T' | ' '));
    let at = timed
        .then(|| match parsed {
            Some(time) if instant => Some(time),
            // a wall time: what offset it says is no offset the pages read
            Some(time) => Some(DateTime {
                offset: None,
                ..time
            }),
            None => DateTime::parse(&first(t, 19).replace(' ', "T")),
        })
        .flatten();
    Some((day, at))
}

/// Where an appointment comes among those of its day: its wall time, one without first
fn order(at: Option<&DateTime>, zone: Option<&Zone>) -> Option<(i64, u8, u8, u8, u32)> {
    let at = at?;
    let utc = Zone::utc();
    let local = match at.offset {
        Some(_) => zone.unwrap_or(&utc).local(at).unwrap_or(*at),
        None => *at,
    };
    let clock = (local.hour, local.minute, local.second, local.micro);
    Some((local.date.ordinal(), clock.0, clock.1, clock.2, clock.3))
}

/// The profile's upcoming appointments from `today` on, each once, by day and time
pub(super) fn appointments(
    records: &Records,
    rows: &Rows,
    today: Date,
    zone: Option<&Zone>,
    server: &Zone,
) -> Vec<Appointment> {
    let mut imports: Vec<_> = rows.imports.iter().collect();
    imports.sort_by_key(|i| i.id);
    let labels = records.rest.get("imports").and_then(object);
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for import in imports {
        let label = labels
            .and_then(|all| all.get(&import.id.to_string()))
            .and_then(object);
        let label = said_of(label.and_then(|l| l.get("label")));
        let upcoming = object(&import.meta).and_then(|meta| meta.get("upcoming"));
        for item in items(upcoming).iter().filter_map(object) {
            let t = text_of(item.get("t"));
            let Some((day, at)) = when_of(&t, zone, server) else {
                continue;
            };
            let days_on = day.ordinal() - today.ordinal();
            if !(0..=AHEAD_DAYS).contains(&days_on) {
                continue;
            }
            let ident = ident(item);
            if !seen.insert(ident.clone()) {
                continue;
            }
            let [title, place, who] =
                ["title", "where", "who"].map(|k| strip(&said_of(item.get(k))).to_owned());
            out.push(Appointment {
                day,
                at,
                ident,
                title,
                place,
                who,
                source: label.clone(),
            });
        }
    }
    out.sort_by_cached_key(|a| (a.day.ordinal(), order(a.at.as_ref(), zone)));
    out
}

/// A day on which panels are expected, by the rhythm of their past draws
pub(super) struct Expected {
    pub(super) day: Date,
    pub(super) panels: Vec<String>,
    pub(super) gap: i64,
    pub(super) last: Date,
}

/// `expected_labs` over the days each panel was drawn
pub(super) fn expected(draws: IndexMap<String, BTreeSet<i64>>, today: Date) -> Vec<Expected> {
    let mut by_day: BTreeMap<i64, Expected> = BTreeMap::new();
    for (panel, days) in draws {
        if days.len() < DRAWS_MIN {
            continue;
        }
        let days: Vec<i64> = days.into_iter().rev().take(DRAWS_MIN).collect();
        let mut gaps: Vec<i64> = days
            .windows(2)
            .filter_map(|w| match w {
                [later, earlier] => Some(later - earlier),
                _ => None,
            })
            .collect();
        gaps.sort_unstable();
        let (Some(&mid), Some(&last)) = (gaps.get(gaps.len() / 2), days.first()) else {
            continue;
        };
        // each recent gap within a quarter of their median
        if !GAPS.contains(&mid) || gaps.iter().any(|g| 4 * (g - mid).abs() > mid) {
            continue;
        }
        let next = (last + mid).min(CALENDAR_END.ordinal());
        // well past due: the rhythm has stopped
        if next > LAST_DAY.ordinal() || next < today.ordinal() - mid / 2 {
            continue;
        }
        let (Some(day), Some(last)) = (Date::from_ordinal(next), Date::from_ordinal(last)) else {
            continue;
        };
        let on = by_day.entry(next).or_insert_with(|| Expected {
            day,
            panels: Vec::new(),
            gap: mid,
            last,
        });
        on.panels.push(panel);
    }
    let mut out: Vec<Expected> = by_day.into_values().collect();
    for on in &mut out {
        on.panels.sort();
    }
    out
}

/// The days each panel of the profile's lab series was drawn, the series as charted
pub(super) fn draws(
    rows: &Rows,
    ctx: &Ctx<'_>,
) -> Result<IndexMap<String, BTreeSet<i64>>, LogicError> {
    let bodies = rows.bodies()?;
    let mut days: HashMap<i64, Vec<i64>> = HashMap::new();
    for (row, held) in rows.results.iter().zip(&bodies.results) {
        let t = match &held.body {
            Value::Array(point) => point.first(),
            Value::Object(point) => point.get("t"),
            _ => None,
        };
        if let Some(day) = Date::parse(first(&text_of(t), 10)) {
            days.entry(row.series_id).or_default().push(day.ordinal());
        }
    }
    let mut left = 0;
    let saved = map::saved(rows, bodies.series.clone(), ctx.edition, &mut left);
    let shown = map::refiled(rows, &saved, &ctx.shelf.labs, ctx.pepper);
    let mut draws: IndexMap<String, BTreeSet<i64>> = IndexMap::new();
    for series in &saved {
        if truthy(series.body.get("watch")) {
            continue;
        }
        let panel = Some(said_of(series.body.get("panel"))).filter(|p| !p.is_empty());
        let panel = panel.unwrap_or_else(|| match shown.shown(series.id) {
            Some(name) => name.to_owned(),
            None => said_of(series.body.get("name")),
        });
        let panel = strip(&panel);
        let Some(its) = days.get(&series.id).filter(|_| !panel.is_empty()) else {
            continue;
        };
        draws.entry(panel.to_owned()).or_default().extend(its);
    }
    Ok(draws)
}

/// Whether `user` is among those who chose to show words in their own feed, as Python compares an id
fn among(people: &[Value], user: i64) -> bool {
    let is = |id: &Value| match id {
        Value::Int(Int::Small(n)) => *n == user,
        Value::Float(x) => format!("{x:?}") == format!("{user}.0"),
        Value::Bool(b) => i64::from(*b) == user,
        _ => false,
    };
    people
        .iter()
        .filter_map(object)
        .any(|p| p.get("id").is_some_and(is))
}

/// A dated thing the person keeps: its day, its identifier, and the words for one who chose to see them
pub(super) struct Dated {
    pub(super) day: Date,
    pub(super) ident: String,
    pub(super) words: Option<String>,
}

/// Each row's day and words, in the rows' order; one that can't be read is named in `left_out`
fn dated<'r, T: 'r>(
    table: &'static str,
    rows: impl Iterator<Item = (i64, &'r T)>,
    left_out: &mut Vec<LeftOut>,
    one: impl Fn(&'r T) -> Read,
) -> Vec<(i64, Date, Option<String>)> {
    let mut all: Vec<_> = rows.collect();
    all.sort_by_key(|&(id, _)| id);
    let mut out = Vec::new();
    for (id, row) in all {
        match one(row) {
            Read::Dated(day, words) => out.push((id, day, words)),
            Read::Nothing => {}
            Read::Unread => left_out.push(LeftOut {
                table: Table(table),
                id,
            }),
        }
    }
    out
}

/// What a row gives a feed
enum Read {
    Dated(Date, Option<String>),
    /// Nothing, as one done or answered
    Nothing,
    Unread,
}

/// The follow-ups not done, with a date
pub(super) fn followups(rows: &Rows, user: Option<i64>, left_out: &mut Vec<LeftOut>) -> Vec<Dated> {
    let all = rows.followups.iter().map(|r| (r.id, r));
    let found = dated("followups", all, left_out, |row| {
        let Some(body) = object(&row.body) else {
            return Read::Unread;
        };
        if truthy(body.get("done")) || !truthy(body.get("due")) {
            return Read::Nothing;
        }
        let shown = words_for(body, row.created_by, &row.created_name, row.changed_by);
        let words = user
            .is_some_and(|user| among(&shown, user))
            .then(|| said_of(body.get("text")))
            .filter(|words| !words.is_empty());
        let day = match body.get("due") {
            Some(Value::Str(due)) => Date::parse(due),
            _ => None,
        };
        day.map_or(Read::Unread, |day| Read::Dated(day, words))
    });
    named("followup", found)
}

fn named(kind: &str, found: Vec<(i64, Date, Option<String>)>) -> Vec<Dated> {
    let one = |(id, day, words)| Dated {
        day,
        ident: format!("{kind}|{id}"),
        words,
    };
    found.into_iter().map(one).collect()
}

/// The records requests waiting for an answer, on the day of the response by the rule picked
pub(super) fn records_requests(
    rows: &Rows,
    user: Option<i64>,
    left_out: &mut Vec<LeftOut>,
) -> Vec<Dated> {
    let all = rows.records_requests.iter().map(|r| (r.id, r));
    let found = dated("records_requests", all, left_out, |row| {
        let Some(body) = object(&row.body) else {
            return Read::Unread;
        };
        match body.get("status") {
            Some(Value::Str(status)) if status == "waiting" || status == "extended" => {}
            Some(_) => return Read::Nothing,
            None => return Read::Unread,
        }
        let due = requests::due(body);
        let extended = due.extended.filter(|_| truthy(body.get("extended")));
        let shown = words_for(body, row.created_by, &row.created_name, row.changed_by);
        let words = user.is_some_and(|user| among(&shown, user)).then(|| {
            format!(
                "Records request to {}: response due",
                text_of(body.get("to"))
            )
        });
        let day = extended.or(due.first);
        day.map_or(Read::Unread, |day| Read::Dated(day, words))
    });
    named("request", found)
}

/// What an appeal's date is, of a claim or of a bill
fn appeal_said(what: &str, bill: bool) -> &'static str {
    match (what, bill) {
        ("file", false) => "Appeal file-by date",
        ("decide", false) => "Appeal decision due",
        (_, false) => "Appeal next-level date",
        ("file", true) => "Bill dispute file-by date",
        ("decide", true) => "Bill dispute decision due",
        (_, true) => "Bill dispute next-level date",
    }
}

/// Each open appeal on its next date
pub(super) fn claim_appeals(
    rows: &Rows,
    records: &Records,
    user: Option<i64>,
    left_out: &mut Vec<LeftOut>,
) -> Vec<Dated> {
    // the appeals a later level came after
    let after: HashSet<i64> = rows
        .claim_appeals
        .iter()
        .filter_map(|row| match object(&row.body)?.get("prev") {
            Some(Value::Int(Int::Small(prev))) => Some(*prev),
            _ => None,
        })
        .collect();
    // who the claims were from is read once, and only for words
    let providers = OnceCell::new();
    let all = rows.claim_appeals.iter().map(|r| (r.id, r));
    let found = dated("claim_appeals", all, left_out, |row| {
        let Some(body) = object(&row.body) else {
            return Read::Unread;
        };
        let texts = ["status", "rule", "level"].map(|k| matches!(body.get(k), Some(Value::Str(_))));
        if texts.contains(&false) {
            return Read::Unread;
        }
        let Some(Value::Object(due)) = appeals::due(body) else {
            return Read::Nothing;
        };
        let day = said_of(due.get("day"));
        let decided = matches!(body.get("status"), Some(Value::Str(s)) if s == "decided");
        if day.is_empty() || decided && after.contains(&row.id) {
            return Read::Nothing;
        }
        let shown = words_for(body, None, "", None);
        let words = user.is_some_and(|user| among(&shown, user)).then(|| {
            let bill = matches!(body.get("of"), Some(Value::Str(of)) if of == "bill");
            let said = appeal_said(&said_of(due.get("what")), bill);
            let providers = providers.get_or_init(|| appeals::providers(records));
            match providers.get(&row.id).filter(|p| !p.is_empty()) {
                Some(provider) => format!("{said}: {provider}"),
                None => said.to_owned(),
            }
        });
        Date::parse(&day).map_or(Read::Unread, |day| Read::Dated(day, words))
    });
    named("appeal", found)
}
