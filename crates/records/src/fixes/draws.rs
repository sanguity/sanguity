//! A lab day or a lab event given another date: its own results move with it (`server/drawdates.py`).
//!
//! - Every date counts from the times before any date was fixed, with results' own fixes applied.
//! - A lab day takes the new time; its lab events and results move by as many days. One at the lab day's own time takes
//!   its new clock too, any other keeps its own. A time with an offset is read as the person who fixed the date saw it,
//!   and the new one is written with none.
//! - A lab event with a date of its own is at that. One off its lab day's day gets a lab day of its own.
//! - Merged into it, a lab day or lab event of the same day with no date of its own fixed moves along.
//! - A result whose own date was fixed later stays where that put it.
//! - An exact copy, in a lab event hidden before, of a result moved is the one moved, and is left out.

use std::borrow::Cow;
use std::cmp::Reverse;
use std::collections::{BTreeSet, BinaryHeap, HashMap, HashSet};
use std::rc::Rc;

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Value, py_str};
use pycompat::text::{first, join_words, strip};
use pycompat::zone::Zone;

use super::apply::shift::{move_day, parse};
use super::apply::{Work, id_of, int, object, same_key, set, text, texts, weight};
use crate::base::names::{EDITED_DAY, FOLDED, IDENT, ON_DRAW, ROWS_FROM};
use crate::calc::ranges::agree;
use crate::calc::units::{self, text_of, truthy};
use crate::error::LogicError;
use crate::import::clinical::lab_day_title;
use crate::keys::marks::{keys_for, pair_hash, with_imp};
use crate::keys::names::unit_key;
use crate::labs::points::{self, Field};
use crate::labs::same::drawer::{Drawer, Place};
use crate::labs::same::{Held, said};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Point, Records, Series};
use crate::snapshot::unread::Unread;

/// Ids of the events a correction splits off or makes up: apart from those of the records
pub(super) const SYNTH_BASE: i64 = 1_000_000_000;

const NEVER: i64 = i64::MAX;

/// A result: its series' place, whether it is one in words, and its own place
type At = (usize, bool, usize);

// ---------------------------------------------------------------- times

/// `str(t or "")[:10]`
fn day(t: &str) -> &str {
    first(t, 10)
}

/// A time as a clock in the zone shows it, without an offset; None for what isn't a time
fn wall(t: &str, zone: &Zone) -> Option<pycompat::date::DateTime> {
    let mut at = parse(t)?;
    if at.offset.is_some() {
        at = zone.local(&at).unwrap_or(at);
        at.offset = None;
    }
    Some(at)
}

fn same_day(a: &str, b: &str, zone: &Zone) -> bool {
    match (wall(a, zone), wall(b, zone)) {
        (Some(x), Some(y)) => x.date == y.date,
        _ => day(a) == day(b),
    }
}

/// The time `t` of what a lab day or a lab event holds, moved with it from `was` to `to`; on `to`'s own day where it
/// can't be worked out
fn moved(t: &str, was: &str, to: &str, zone: &Zone) -> String {
    let (Some(at), Some(a), Some(b)) = (wall(t, zone), wall(was, zone), wall(to, zone)) else {
        return move_day(t, day(to));
    };
    let shifted = at.date.ordinal() + (b.date.ordinal() - a.date.ordinal());
    let on = pycompat::date::Date::from_ordinal(shifted)
        .map_or_else(|| day(to).to_owned(), |d| d.isoformat());
    if t.chars().count() == 10 {
        return on;
    }
    let clock = if (at.hour, at.minute) == (a.hour, a.minute) {
        b
    } else {
        at
    };
    format!(
        "{on}T{:02}:{:02}:{:02}",
        clock.hour, clock.minute, clock.second
    )
}

/// The most bytes [`moved`] answers with, for a time `t` moved to `to`'s day
fn moved_length(t: &str, to: &str) -> usize {
    t.len().saturating_add(to.len()).saturating_add(20)
}

// ---------------------------------------------------------------- the rows that show a result

/// The bytes of a series' own texts, which every look for one of its results reads
pub(super) fn series_texts(series: &Series) -> usize {
    let held = ["key", "name", "unit", "unitAsk", "loinc", "imp"];
    let held = held.iter().filter_map(|&key| series.rest.get(key));
    let own = series.name.len() + series.unit.as_ref().map_or(0, |unit| unit.len());
    held.map(texts).fold(own, usize::saturating_add)
}

/// The bytes of a result's texts
pub(super) fn point_texts(point: &Point) -> usize {
    let held = point.rest.iter().map(texts);
    held.fold(point.t.len(), usize::saturating_add)
}

/// The bytes of one result of a series' two lists
fn result_texts(series: &Series, txt: bool, k: usize) -> usize {
    if !txt {
        return series.points.get(k).map_or(0, point_texts);
    }
    match series.rest.get("txt") {
        Some(Value::Array(items)) => items.get(k).map_or(0, texts),
        _ => 0,
    }
}

/// An event's time as a text, copied only where it is held as something else
pub(super) fn time_in(event: &Event) -> Cow<'_, str> {
    match &event.t {
        Some(t) => Cow::Borrowed(t),
        None => Cow::Owned(text_of(event.rest.get("t"))),
    }
}

/// Of the drawer's rows that may show a result, those that do, where its unit or its time tells them apart
pub(super) fn pick_rows<'t>(
    candidates: Vec<Place>,
    series: &Series,
    time: &str,
    details: &Map,
    time_of: &dyn Fn(i64) -> Cow<'t, str>,
    work: &mut Work,
) -> Result<Vec<Place>, LogicError> {
    if candidates.len() <= 1 {
        return Ok(candidates);
    }
    // the units and times compared
    let unit_cell = |&(event, row): &Place| match details.get(&event.to_string()) {
        Some(Value::Object(d)) => match d.get("rows") {
            Some(Value::Array(rows)) => match rows.get(row) {
                Some(Value::Array(cells)) => cells.get(2).map_or(0, texts),
                _ => 0,
            },
            _ => 0,
        },
        _ => 0,
    };
    let own = series_texts(series).saturating_add(time.len());
    let bytes = candidates
        .iter()
        .map(|c| unit_cell(c).saturating_add(time.len()));
    work.read(bytes.fold(own, usize::saturating_add))?;
    let unit = match &series.unit {
        Some(unit) => unit.to_string(),
        None => text_of(series.rest.get("unit")),
    };
    let wanted = unit_key(&unit);
    let alike = |&(event, row): &Place| {
        let Some(Value::Object(d)) = details.get(&event.to_string()) else {
            return false;
        };
        let Some(Value::Array(rows)) = d.get("rows") else {
            return false;
        };
        matches!(rows.get(row), Some(Value::Array(cells))
            if unit_key(&text_of(cells.get(2))) == wanted)
    };
    let by_unit: Vec<Place> = candidates.iter().filter(|c| alike(c)).copied().collect();
    let candidates = if by_unit.is_empty() {
        candidates
    } else {
        by_unit
    };
    if candidates.len() <= 1 {
        return Ok(candidates);
    }
    // one value twice on a day, at different times
    for width in [time.chars().count(), 16] {
        if width < 16 {
            continue;
        }
        let there = |&(event, _): &Place| first(&time_of(event), width) == first(time, width);
        let by_time: Vec<Place> = candidates.iter().filter(|c| there(c)).copied().collect();
        if !by_time.is_empty() {
            return Ok(by_time);
        }
    }
    Ok(candidates)
}

// ---------------------------------------------------------------- before anything moves

/// What the dates go by from before a result's own fix moved any
pub(super) struct Before {
    /// Each lab day's and lab event's time
    base: HashMap<i64, String>,
    /// Each lab event, by the lab day that lists it
    own: IndexMap<i64, i64>,
    /// A lab event split off by a result's fix, to the one its rows were in
    pub split: HashMap<i64, i64>,
    /// A result's correction made in place of an earlier one, to the first's id
    again: HashMap<i64, i64>,
}

fn lab_kind(event: &Event) -> bool {
    matches!(&*event.kind, "lab" | "labitem")
}

fn time_of(event: &Event) -> String {
    text_of(event.get("t").as_deref())
}

fn imp_of(event: &Event) -> Value {
    event.get("imp").map_or(Value::Null, |v| v.into_owned())
}

/// The ids a lab day's details list
fn listed(details: &Map, id: i64) -> &[Value] {
    match details.get(&id.to_string()) {
        Some(Value::Object(d)) => match d.get("ids") {
            Some(Value::Array(ids)) => ids,
            _ => &[],
        },
        _ => &[],
    }
}

/// Each lab event by the first lab day that lists it
fn own(events: &[Event], details: &Map) -> IndexMap<i64, i64> {
    let items: HashSet<i64> = events
        .iter()
        .filter(|e| &*e.kind == "labitem")
        .map(|e| e.id)
        .collect();
    let mut out = IndexMap::new();
    for event in events.iter().filter(|e| &*e.kind == "lab") {
        for id in listed(details, event.id).iter().filter_map(id_of) {
            if items.contains(&id) {
                out.entry(id).or_insert(event.id);
            }
        }
    }
    out
}

pub(super) fn before(events: &[Event], details: &Map, again: HashMap<i64, i64>) -> Before {
    let labs = events.iter().filter(|e| lab_kind(e));
    Before {
        base: labs.map(|e| (e.id, time_of(e))).collect(),
        own: own(events, details),
        split: HashMap::new(),
        again,
    }
}

// ---------------------------------------------------------------- the dates

/// A date fixed by a correction
pub(super) struct Fix {
    pub id: i64,
    /// The time typed
    pub to: String,
    /// The zone it was typed in
    pub zone: Zone,
}

/// A lab day or a lab event
struct Lab {
    /// A lab day, else a lab event
    day: bool,
    imp: Value,
    t: String,
}

/// A lab event, or one all of whose results left by their own fixes
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Member {
    Here(i64),
    Left(i64),
}

impl Member {
    fn id(self) -> i64 {
        match self {
            Member::Here(id) | Member::Left(id) => id,
        }
    }
}

/// Of the lab events those listed there, and those a row has put there
#[derive(Default)]
struct Each<T> {
    there: T,
    put: T,
}

impl<T> Each<T> {
    fn of(&mut self, put: bool) -> &mut T {
        if put { &mut self.put } else { &mut self.there }
    }
}

/// A lab event with a date of its own, the last fixed first: the correction, its place among those seen, its id and
/// whether its results all left it
type Latest = (i64, Reverse<usize>, i64, bool);

/// What placing the lab days and lab events made
pub(super) struct Placed {
    /// The lab days made up
    pub made: Vec<Event>,
    /// The lab days whose lists changed
    pub changed: BTreeSet<String>,
    /// Each correction, to the events it changed
    pub applied: HashMap<i64, Vec<i64>>,
}

pub(super) struct Draws {
    ev: IndexMap<i64, Lab>,
    own: IndexMap<i64, i64>,
    /// Each merged-in lab day or lab event, to the one it's in
    into: HashMap<i64, i64>,
    roots: HashMap<i64, i64>,
    fix: HashMap<i64, Rc<Fix>>,
    hits: IndexMap<i64, Vec<i64>>,
    /// Each result's time
    times: IndexMap<At, String>,
    /// The lab events whose rows show a result
    of: IndexMap<At, Rc<[i64]>>,
    row: HashMap<Place, At>,
    /// A result no row shows, to its day's only lab day
    bare: HashMap<At, Rc<[i64]>>,
    /// The first correction that fixed the own date of a result of a lab event, 0 where one has none
    from: HashMap<i64, i64>,
    /// The result's own fix, by its id, 0 for none
    row_edit: HashMap<At, i64>,
    /// The lab days' and lab events' times before any result's fix
    first: HashMap<i64, String>,
    native: IndexMap<i64, i64>,
    /// The correction that took the last of a lab event's results out by its row
    gone: HashMap<i64, i64>,
    /// Each one's new time
    t: HashMap<i64, String>,
    /// The fix that moved each last
    by: IndexMap<i64, Rc<Fix>>,
    /// The lab events that moved as their lab day did
    along: HashSet<i64>,
    /// A lab day's lab events that went off its day, each with the correction that took one from the other
    left: HashMap<i64, Vec<(i64, i64)>>,
    moved: IndexMap<At, i64>,
    /// The server's zone
    zone: Zone,
}

impl Draws {
    /// `dates`: each correction with the ids it finds, oldest first; `merges`: each merged-in lab day or lab event to
    /// the one it's in, whether or not either is hidden. The records are as they are before anything is moved, hidden
    /// or merged, but for results' own fixes; `before`: from before those, where there are any.
    pub fn new(
        dates: Vec<(Fix, Vec<i64>)>,
        merges: HashMap<i64, i64>,
        records: &Records,
        before: Option<Before>,
        ctx: &Ctx,
        work: &mut Work,
    ) -> Result<Draws, LogicError> {
        let ev: IndexMap<i64, Lab> = records
            .events
            .iter()
            .filter(|e| lab_kind(e))
            .map(|e| {
                let lab = Lab {
                    day: &*e.kind == "lab",
                    imp: imp_of(e),
                    t: time_of(e),
                };
                (e.id, lab)
            })
            .collect();
        let own = own(&records.events, &records.details);
        let mut fix = HashMap::new();
        let mut hits = IndexMap::new();
        for (one, ids) in dates {
            if parse(&one.to).is_some() {
                let one = Rc::new(one);
                work.spend(ids.len())?;
                for &id in &ids {
                    fix.insert(id, Rc::clone(&one));
                }
                hits.insert(one.id, ids);
            }
        }
        let Before {
            base: first,
            own: native,
            split,
            again,
        } = before.unwrap_or_else(|| Before {
            base: ev.iter().map(|(&i, lab)| (i, lab.t.clone())).collect(),
            own: own.clone(),
            split: HashMap::new(),
            again: HashMap::new(),
        });
        let mut draws = Draws {
            ev,
            own,
            into: merges,
            roots: HashMap::new(),
            fix,
            hits,
            times: IndexMap::new(),
            of: IndexMap::new(),
            row: HashMap::new(),
            bare: HashMap::new(),
            from: HashMap::new(),
            row_edit: HashMap::new(),
            first,
            native,
            gone: HashMap::new(),
            t: HashMap::new(),
            by: IndexMap::new(),
            along: HashSet::new(),
            left: HashMap::new(),
            moved: IndexMap::new(),
            zone: ctx.zone.clone(),
        };
        draws.pair(records, ctx, work)?;
        let mut marks: HashMap<i64, Vec<i64>> = HashMap::new();
        for (&x, of) in &draws.of {
            let own = draws.row_edit(x);
            for &i in of.iter() {
                let lowest = draws.from.entry(i).or_insert(own);
                *lowest = (*lowest).min(own);
                let there = split.get(&i).copied().unwrap_or(i);
                let first = again.get(&own).copied().unwrap_or(own);
                marks.entry(there).or_default().push(first);
            }
        }
        for &i in draws.native.keys() {
            let last = marks
                .get(&i)
                .filter(|ids| ids.iter().all(|&id| id != 0))
                .and_then(|ids| ids.iter().max());
            draws.gone.insert(i, last.copied().unwrap_or(NEVER));
        }
        draws.times_of(work)?;
        Ok(draws)
    }

    fn row_edit(&self, x: At) -> i64 {
        self.row_edit.get(&x).copied().unwrap_or_default()
    }

    /// Which lab events' rows show each result
    fn pair(&mut self, records: &Records, ctx: &Ctx, work: &mut Work) -> Result<(), LogicError> {
        let mut drawer = Drawer::of(records, ctx);
        let mut days: HashMap<(String, &str), Vec<i64>> = HashMap::new();
        for (&i, lab) in self.ev.iter().filter(|(_, lab)| lab.day) {
            days.entry((same_key(&lab.imp), day(&lab.t)))
                .or_default()
                .push(i);
        }
        let ev = &self.ev;
        let time_of = |i: i64| Cow::Borrowed(ev.get(&i).map_or("", |e| e.t.as_str()));
        // results of one series by the same rows
        let mut alike: IndexMap<(usize, bool, Vec<Place>), Vec<At>> = IndexMap::new();
        for (n, series) in records.labs.iter().enumerate() {
            if truthy(series.rest.get("watch")) {
                continue;
            }
            let head = series_texts(series);
            work.read(head)?;
            let canon = units::canon(series, &ctx.shelf.labs);
            let imp = same_key(series.rest.get("imp").unwrap_or(&Value::Null));
            let texts: &[Value] = match series.rest.get("txt") {
                Some(Value::Array(texts)) => texts,
                _ => &[],
            };
            let numbers = series.points.iter().enumerate().map(|(k, point)| {
                let held = Held::point(point);
                ((n, false, k), point.t.to_string(), held)
            });
            let words = texts.iter().enumerate().filter_map(|(k, item)| {
                let Value::Array(items) = item else {
                    return None;
                };
                let time = text_of(Some(items.first()?));
                Some(((n, true, k), time, Held::list(items)))
            });
            let marks = series.rest.get(EDITED_DAY);
            for (x, time, held) in numbers.chain(words) {
                work.spend(1)?;
                let (_, txt, k) = x;
                let bytes = head.saturating_add(canon.len());
                work.read(bytes.saturating_add(result_texts(series, txt, k)))?;
                let mark = match marks {
                    Some(Value::Object(marks)) => marks.get(&mark_name(txt, k)),
                    _ => None,
                };
                let own = match mark {
                    Some(Value::Object(mark)) => mark.get("id").and_then(id_of),
                    _ => None,
                };
                if let Some(own) = own {
                    self.row_edit.insert(x, own);
                }
                let (named, unit_alone) = drawer.every_row_of(series, &canon, &held);
                work.spend(named.len() + unit_alone.len())?;
                let has_name = !named.is_empty();
                let rows = if has_name { named } else { unit_alone };
                let at = pick_rows(rows, series, &time, &records.details, &time_of, work)?;
                let events: HashSet<i64> = at.iter().map(|&(i, _)| i).collect();
                if has_name || events.len() == 1 {
                    alike.entry((n, txt, at)).or_default().push(x);
                } else if at.is_empty()
                    && let Some(ds) = days.get(&(imp.clone(), day(&time)))
                    && let [only] = ds.as_slice()
                {
                    self.bare.insert(x, Rc::from([*only]));
                }
                self.times.insert(x, time);
            }
        }
        for ((_, _, at), xs) in alike {
            // as many results as rows: a row each; else one result in several reports
            let every: Rc<[i64]> = at.iter().map(|&(i, _)| i).collect();
            for (j, &x) in xs.iter().enumerate() {
                let mine: Vec<Place> = if xs.len() == at.len() {
                    at.get(j).copied().into_iter().collect()
                } else {
                    at.clone()
                };
                work.spend(mine.len())?;
                let events = if mine.len() == every.len() {
                    Rc::clone(&every)
                } else {
                    mine.iter().map(|&(i, _)| i).collect()
                };
                self.of.insert(x, events);
                for row in mine {
                    self.row.entry(row).or_insert(x);
                }
            }
        }
        Ok(())
    }

    fn from(&self, i: i64) -> i64 {
        self.from.get(&i).copied().unwrap_or_default()
    }

    /// The lab day or lab event `i` is in, through every merge
    fn root(&mut self, i: i64) -> i64 {
        let mut path = Vec::new();
        let mut end = i;
        while let Some(&known) = self.roots.get(&end).or_else(|| self.into.get(&end)) {
            path.push(end);
            end = known;
            // merges that go round can't be made, as a merged-in event is found by no later one
            if path.len() > self.into.len() {
                break;
            }
        }
        for step in path {
            self.roots.insert(step, end);
        }
        end
    }

    /// The lab day or lab event `x` is merged into and moves along with: one whose date (or lab day's) is fixed, `x`
    /// being of the same day, with no date fixed of its own or, unless it's the same, of its own lab day
    fn leads(&mut self, x: i64, work: &mut Work) -> Result<Option<i64>, LogicError> {
        let h = self.root(x);
        let (a, b) = (self.own.get(&x).copied(), self.own.get(&h).copied());
        if h == x
            || self.fix.contains_key(&x)
            || a.is_some_and(|a| self.fix.contains_key(&a) && Some(a) != b)
            || (a.is_some() && a == b && !self.fix.contains_key(&h))
        {
            return Ok(None);
        }
        let Some(f) = self.fix.get(&h).or_else(|| self.fix.get(&b?)) else {
            return Ok(None);
        };
        let (Some(mine), Some(theirs)) = (self.ev.get(&x), self.ev.get(&h)) else {
            return Ok(None);
        };
        work.read(mine.t.len().saturating_add(theirs.t.len()))?;
        Ok((self.from(h) <= f.id && same_day(&mine.t, &theirs.t, &f.zone)).then_some(h))
    }

    fn put(&mut self, i: i64, t: String, fix: Rc<Fix>) {
        self.t.insert(i, t);
        self.by.insert(i, fix);
    }

    fn base(&self, i: i64) -> &str {
        self.ev.get(&i).map_or("", |lab| &lab.t)
    }

    /// Each lab day's and lab event's new time
    fn times_of(&mut self, work: &mut Work) -> Result<(), LogicError> {
        self.t = self.ev.iter().map(|(&i, lab)| (i, lab.t.clone())).collect();
        let ids: Vec<i64> = self.ev.keys().copied().collect();
        let mut lead = IndexMap::new();
        for &x in &ids {
            if let Some(h) = self.leads(x, work)? {
                lead.insert(x, h);
            }
        }
        let mut items: HashMap<i64, Vec<i64>> = HashMap::new();
        let mut natives: HashMap<i64, Vec<i64>> = HashMap::new();
        let mut merged: HashMap<i64, Vec<i64>> = HashMap::new();
        for &i in &ids {
            let item = self.ev.get(&i).is_some_and(|lab| !lab.day);
            if !item || lead.contains_key(&i) {
                continue;
            }
            if let Some(&a) = self.own.get(&i) {
                let a = self.root(a);
                items.entry(a).or_default().push(i);
            } else if let Some(fix) = self.fix.get(&i).cloned() {
                work.copy(fix.to.len())?;
                self.put(i, fix.to.clone(), fix);
            }
        }
        let native: Vec<(i64, i64)> = self.native.iter().map(|(&i, &a)| (i, a)).collect();
        for (i, a) in native {
            if self.ev.contains_key(&a) && !lead.contains_key(&i) {
                let a = self.root(a);
                natives.entry(a).or_default().push(i);
            }
        }
        let mut into: Vec<i64> = self.into.keys().copied().collect();
        into.sort_unstable();
        for d in into {
            if self.ev.get(&d).is_some_and(|lab| lab.day) {
                let a = self.root(d);
                merged.entry(a).or_default().push(d);
            }
        }
        let mut days = BTreeSet::new();
        for (&i, lab) in &self.ev {
            if !self.fix.contains_key(&i) {
                continue;
            }
            let found = if lab.day {
                [Some(i), None]
            } else {
                [self.own.get(&i).copied(), self.native.get(&i).copied()]
            };
            days.extend(
                found
                    .into_iter()
                    .flatten()
                    .filter(|d| self.ev.contains_key(d)),
            );
        }
        let mut groups = BTreeSet::new();
        for d in days {
            groups.insert(self.root(d));
        }
        for a in groups {
            let group = Group {
                a,
                items: items.get(&a).map_or(&[], Vec::as_slice),
                natives: natives.get(&a).map_or(&[], Vec::as_slice),
                merged: merged.get(&a).map_or(&[], Vec::as_slice),
            };
            self.settle(&group, &lead, work)?;
        }
        for (&x, &h) in &lead {
            if self.ev.get(&x).is_some_and(|lab| !lab.day)
                && let (Some(fix), Some(t)) = (self.by.get(&h).cloned(), self.t.get(&h))
            {
                let (own, lead) = (self.base(x), self.base(h));
                work.read(own.len() + lead.len() + t.len())?;
                work.copy(moved_length(own, t))?;
                let t = moved(own, lead, t, &fix.zone);
                self.put(x, t, fix);
            }
        }
        Ok(())
    }

    /// A lab day, with the lab days merged into it: each date fixed, and each lab event emptied by its rows, in the
    /// order it was done, so nothing done later changes what a fix moved. A lab event imported in them whose results
    /// all left by their rows is there until the last did. One a row put there goes along with a lab day fixed later
    /// if it's on its day, but holds the lab day only once none imported there is left.
    fn settle(
        &mut self,
        group: &Group<'_>,
        lead: &IndexMap<i64, i64>,
        work: &mut Work,
    ) -> Result<(), LogicError> {
        let a = group.a;
        let went: Vec<i64> = group
            .merged
            .iter()
            .copied()
            .filter(|d| lead.get(d) == Some(&a))
            .collect();
        let days: Vec<i64> = std::iter::once(a)
            .chain(group.merged.iter().copied())
            .collect();
        let mut was_in: IndexMap<Member, i64> = IndexMap::new();
        let mut gone: IndexMap<Member, i64> = IndexMap::new();
        for &i in group.natives {
            let at = self.gone.get(&i).copied().unwrap_or(NEVER);
            let key = if at == NEVER {
                Member::Here(i)
            } else {
                Member::Left(i)
            };
            was_in.insert(key, i);
            gone.insert(key, at);
        }
        let mut home: HashMap<Member, i64> = group
            .items
            .iter()
            .filter_map(|&i| Some((Member::Here(i), *self.own.get(&i)?)))
            .collect();
        for (&key, &i) in &was_in {
            if let Some(&d) = self.native.get(&i) {
                home.insert(key, d);
            }
        }
        let mut first: HashMap<Member, String> = HashMap::new();
        for &i in group.items {
            first.insert(Member::Here(i), self.base(i).to_owned());
        }
        for &d in &days {
            let held = (!group.natives.is_empty())
                .then(|| self.first.get(&d))
                .flatten();
            let t = held.map_or_else(|| self.base(d).to_owned(), Clone::clone);
            first.insert(Member::Here(d), t);
        }
        for (&key, &i) in &was_in {
            let t = self.first.get(&i).cloned().unwrap_or_default();
            first.insert(key, t);
        }
        let mut at = first.clone();
        let mut by: HashMap<Member, Rc<Fix>> = HashMap::new();
        let mut off: HashMap<Member, Rc<Fix>> = HashMap::new();
        let fixed_ids: BTreeSet<i64> = days
            .iter()
            .chain(group.items)
            .chain(group.natives)
            .copied()
            .filter(|i| self.fix.contains_key(i))
            .collect();
        // each date fixed and each lab event emptied, by the correction that did it
        let mut steps: Vec<(i64, Member)> = fixed_ids
            .iter()
            .filter_map(|&i| Some((self.fix.get(&i)?.id, Member::Here(i))))
            .collect();
        steps.extend(
            gone.iter()
                .filter(|&(_, &r)| r < NEVER)
                .map(|(&k, &r)| (r, k)),
        );
        work.spend(steps.len() + group.items.len() + group.natives.len())?;
        steps.sort_by_key(|&(r, _)| r);

        // kept as the steps go, so that none looks at every lab event: `there`, those a row hasn't taken away yet;
        // `put`, those a row has put there; `bare`, those of each with no fix of their own; `fixed`, those with one,
        // the last fixed first
        let mut there: IndexSet<Member> = gone.keys().copied().collect();
        let mut put: IndexSet<Member> = IndexSet::new();
        let mut leaving: Vec<(i64, Member)> = gone.iter().map(|(&k, &r)| (r, k)).collect();
        leaving.sort_by_key(|&(r, _)| Reverse(r));
        let mut coming: Vec<i64> = group
            .items
            .iter()
            .copied()
            .filter(|&x| !gone.contains_key(&Member::Here(x)))
            .collect();
        coming.sort_by_key(|&x| Reverse(self.from(x)));
        let mut bare = Each {
            there: there.iter().copied().collect::<HashSet<Member>>(),
            put: HashSet::new(),
        };
        let mut fixed: Each<BinaryHeap<Latest>> = Each::default();
        let order: IndexSet<Member> = gone
            .keys()
            .copied()
            .chain(group.items.iter().map(|&x| Member::Here(x)))
            .collect();
        let listers: HashSet<i64> = group
            .items
            .iter()
            .filter_map(|x| self.own.get(x).copied())
            .collect();
        let mut homes: HashMap<i64, Vec<Member>> = HashMap::new();
        for x in gone
            .keys()
            .copied()
            .chain(coming.iter().map(|&x| Member::Here(x)))
        {
            if let Some(&d) = home.get(&x) {
                homes.entry(d).or_default().push(x);
            }
        }
        // whether one is on the lab day's day: `on`, one that is; `ask`, those not looked at since they or the lab day
        // (`seen`) changed
        let (mut on, mut ask, mut seen) = (None::<Member>, Vec::new(), None);
        // whether the days are at their own times
        let mut as_was = false;
        for (rid, i) in steps {
            while let Some(&(r, k)) = leaving.last()
                && r <= rid
            {
                leaving.pop();
                there.shift_remove(&k);
                bare.there.remove(&k);
            }
            while let Some(&x) = coming.last()
                && self.from(x) <= rid
            {
                coming.pop();
                let x = Member::Here(x);
                put.insert(x);
                bare.put.insert(x);
                ask.push(x);
            }
            if let Member::Left(_) = i {
                if there.is_empty() {
                    work.spend(days.len())?;
                    for &d in &days {
                        work.read(self.base(d).len())?;
                        first.insert(Member::Here(d), self.base(d).to_owned());
                    }
                }
            } else if self.ev.get(&i.id()).is_some_and(|lab| !lab.day) {
                let id = i.id();
                let i = if there.contains(&Member::Left(id)) {
                    Member::Left(id)
                } else {
                    i
                };
                let stays = || self.gone.get(&id).copied().unwrap_or_default() <= rid;
                if !there.contains(&i) && (!put.contains(&i) || !stays()) {
                    continue;
                }
                let Some(f) = self
                    .fix
                    .get(&was_in.get(&i).copied().unwrap_or(id))
                    .cloned()
                else {
                    continue;
                };
                work.copy(f.to.len())?;
                at.insert(i, f.to.clone());
                by.insert(i, Rc::clone(&f));
                off.insert(i, Rc::clone(&f));
                if let Member::Here(id) = i {
                    self.along.remove(&id);
                }
                let placed = put.contains(&i);
                bare.of(placed).remove(&i);
                let place = order.get_index_of(&i).unwrap_or_default();
                let left = matches!(i, Member::Left(_));
                fixed.of(placed).push((f.id, Reverse(place), i.id(), left));
                ask.push(i);
                if on == Some(i) {
                    on = None;
                }
            } else {
                let Some(f) = self.fix.get(&i.id()).cloned() else {
                    continue;
                };
                let moving: Vec<i64> = if i.id() == a {
                    std::iter::once(a).chain(went.iter().copied()).collect()
                } else {
                    vec![i.id()]
                };
                let was = at.get(&i).cloned().unwrap_or_default();
                let held: HashSet<i64> = moving.iter().copied().collect();
                let those: Vec<Member> = if i.id() == a {
                    there.iter().chain(&put).copied().collect()
                } else {
                    let homed = homes.get(&i.id()).map_or(&[][..], Vec::as_slice);
                    let still = |x: &&Member| there.contains(*x) || put.contains(*x);
                    homed.iter().filter(still).copied().collect()
                };
                work.spend(those.len() + moving.len())?;
                fn read(at: &HashMap<Member, String>, x: Member) -> &str {
                    at.get(&x).map_or("", String::as_str)
                }
                // each one's time is compared with the day's and with the one typed
                let bytes = those
                    .iter()
                    .map(|&x| read(&at, x).len() + was.len() + f.to.len());
                work.read(bytes.fold(0, usize::saturating_add))?;
                let near: Vec<Member> = those
                    .iter()
                    .copied()
                    .filter(|x| {
                        (put.contains(x) || off.contains_key(x))
                            && same_day(read(&at, *x), &was, &f.zone)
                    })
                    .collect();
                let mine: Vec<Member> = those
                    .iter()
                    .copied()
                    .filter(|x| {
                        there.contains(x)
                            && home.get(x).is_some_and(|d| held.contains(d))
                            && !off.contains_key(x)
                    })
                    .collect();
                // what it moved was all put elsewhere since
                if mine.is_empty() && near.is_empty() && !listers.is_disjoint(&held) {
                    continue;
                }
                for &x in &near {
                    work.copy(moved_length(read(&at, x), &f.to))?;
                    let t = moved(read(&at, x), &was, &f.to, &f.zone);
                    at.insert(x, t);
                    by.insert(x, Rc::clone(&f));
                }
                let own = read(&first, i);
                for &x in &mine {
                    work.copy(moved_length(read(&first, x), &f.to))?;
                    let t = moved(read(&first, x), own, &f.to, &f.zone);
                    at.insert(x, t);
                    by.insert(x, Rc::clone(&f));
                    if let Member::Here(id) = x {
                        self.along.insert(id);
                    }
                }
                for &d in &moving {
                    let d = Member::Here(d);
                    work.copy(moved_length(read(&first, d), &f.to))?;
                    let t = if d == i {
                        f.to.clone()
                    } else {
                        moved(read(&first, d), own, &f.to, &f.zone)
                    };
                    at.insert(d, t);
                    by.insert(d, Rc::clone(&f));
                }
                if on.is_some_and(|on| near.contains(&on) || mine.contains(&on)) {
                    on = None;
                }
                ask.extend(near);
                ask.extend(mine);
                as_was = false;
                continue;
            }
            let held = Member::Here(a);
            let lab_day = at.get(&held).map_or("", String::as_str);
            let zone = by
                .get(&held)
                .map_or_else(|| self.zone.clone(), |f| f.zone.clone());
            let here = if there.is_empty() { &put } else { &there };
            work.read(lab_day.len())?;
            let unseen =
                seen.as_ref()
                    .is_none_or(|(listed, day, named): &(bool, String, String)| {
                        (*listed, day.as_str(), named.as_str())
                            != (!there.is_empty(), lab_day, zone.name())
                    });
            if unseen {
                work.spend(here.len())?;
                let now = (
                    !there.is_empty(),
                    lab_day.to_owned(),
                    zone.name().to_owned(),
                );
                (on, seen) = (None, Some(now));
                ask = here.iter().copied().collect();
            }
            on = on.filter(|x| here.contains(x));
            while on.is_none() {
                let Some(x) = ask.pop() else { break };
                let zone = off.get(&x).map_or(&zone, |f| &f.zone);
                let t = at.get(&x).map_or("", String::as_str);
                work.read(t.len() + lab_day.len())?;
                if here.contains(&x) && same_day(t, lab_day, zone) {
                    on = Some(x);
                }
            }
            if on.is_some() {
                continue;
            }
            let from_put = there.is_empty();
            if !here.is_empty() && bare.of(from_put).is_empty() {
                // the last takes its lab day along
                let fixed = fixed.of(from_put);
                while let Some(&(_, _, id, left)) = fixed.peek() {
                    let x = if left {
                        Member::Left(id)
                    } else {
                        Member::Here(id)
                    };
                    if !here.contains(&x) {
                        fixed.pop();
                        continue;
                    }
                    let Some(f) = off.get(&x).cloned() else { break };
                    let (own, theirs) = (
                        first.get(&held).map_or("", String::as_str),
                        first.get(&x).map_or("", String::as_str),
                    );
                    let there_now = at.get(&x).map_or("", String::as_str);
                    work.read(own.len() + theirs.len() + there_now.len())?;
                    work.copy(moved_length(own, there_now))?;
                    let t = if same_day(own, theirs, &f.zone) {
                        moved(own, theirs, there_now, &f.zone)
                    } else {
                        there_now.to_owned()
                    };
                    at.insert(held, t);
                    by.insert(held, f);
                    break;
                }
                as_was = false;
            } else if there.is_empty() && !as_was {
                // what it lists now was put on its own day
                work.spend(days.len())?;
                for &d in &days {
                    work.read(self.base(d).len())?;
                    let t = self.base(d).to_owned();
                    at.insert(Member::Here(d), t);
                    by.remove(&Member::Here(d));
                }
                as_was = true;
            }
        }
        let settled: BTreeSet<i64> = days.iter().chain(group.items).copied().collect();
        for i in settled {
            let key = Member::Here(i);
            if let Some(f) = by.get(&key)
                && let Some(t) = at.remove(&key)
            {
                let f = Rc::clone(f);
                self.put(i, t, f);
            }
        }
        Ok(())
    }

    /// The lab days and lab events at their new times, each listed by its lab day or one made up
    pub fn place(&mut self, records: &mut Records, work: &mut Work) -> Result<Placed, LogicError> {
        let mut changed: BTreeSet<i64> = self
            .by
            .keys()
            .map(|i| self.own.get(i).copied().unwrap_or(*i))
            .collect();
        let mut made: IndexMap<(String, String), Event> = IndexMap::new();
        let mut used: HashSet<i64> = self.ev.keys().copied().collect();
        let newest = self.hits.keys().copied().max().unwrap_or_default();
        let mut next = SYNTH_BASE.saturating_add(newest.saturating_mul(2));
        let mut away: IndexMap<i64, HashSet<i64>> = IndexMap::new();
        let mut lists: IndexMap<i64, Vec<Value>> = IndexMap::new();
        let own: Vec<(i64, i64)> = self.own.iter().map(|(&i, &a)| (i, a)).collect();
        for (i, a) in own {
            let zone = self.by.get(&i).or_else(|| self.by.get(&a));
            if self.along.contains(&i) || zone.is_none() {
                continue;
            }
            let zone = zone.map_or_else(|| self.zone.clone(), |f| f.zone.clone());
            let root = self.root(a);
            let t = self.t.get(&i).cloned().unwrap_or_default();
            let days = |d: i64| self.t.get(&d).map_or(0, String::len);
            work.read(t.len() + days(a) + days(root))?;
            let on_its_day = [a, root]
                .iter()
                .any(|d| same_day(&t, self.t.get(d).map_or("", String::as_str), &zone));
            if on_its_day {
                continue;
            }
            let rid = [i, a]
                .iter()
                .filter_map(|x| self.by.get(x))
                .map(|f| f.id)
                .max();
            self.left
                .entry(a)
                .or_default()
                .push((i, rid.unwrap_or_default()));
            let on = wall(&t, &zone).map_or_else(|| day(&t).to_owned(), |at| at.date.isoformat());
            let imp = self.ev.get(&i).map_or(Value::Null, |lab| lab.imp.clone());
            let key = (same_key(&imp), on);
            let to = match made.get(&key) {
                Some(event) => event.id,
                None => {
                    while used.contains(&next) {
                        work.spend(1)?;
                        next = next.saturating_add(2);
                    }
                    used.insert(next);
                    // twice: the lab day's own, and what it is placed by
                    work.copy(t.len().saturating_mul(2).saturating_add(weight(&imp)))?;
                    self.t.insert(next, t.clone());
                    made.insert(key, lab_day(next, imp, text(&t), IDENT));
                    next
                }
            };
            lists.entry(to).or_default().push(int(i));
            away.entry(a).or_default().insert(i);
            changed.insert(to);
        }
        for (to, ids) in lists {
            let mut d = Map::new();
            d.insert("type", text("labday"));
            d.insert("ids", Value::Array(ids));
            records.details.insert(to.to_string(), Value::Object(d));
        }
        for (a, gone) in away {
            let kept: Vec<Value> = listed(&records.details, a)
                .iter()
                .filter(|c| !id_of(c).is_some_and(|c| gone.contains(&c)))
                .cloned()
                .collect();
            work.spend(kept.len())?;
            if let Some(Value::Object(d)) = records.details.get_mut(&a.to_string()) {
                d.insert("ids", Value::Array(kept));
            }
        }
        for event in &mut records.events {
            let new = self.t.get(&event.id);
            if let (Some(lab), Some(new)) = (self.ev.get(&event.id), new)
                && lab.t != *new
            {
                work.copy(new.len())?;
                set(event, "t", text(new));
            }
        }
        self.results(records, work)?;
        let mut with_it: HashMap<i64, Vec<i64>> = HashMap::new();
        for (&i, f) in &self.by {
            with_it.entry(f.id).or_default().push(i);
        }
        let mut applied = HashMap::new();
        for (&rid, ids) in &self.hits {
            let along = with_it.get(&rid).into_iter().flatten();
            let all: IndexSet<i64> = ids.iter().chain(along).copied().collect();
            work.spend(all.len())?;
            applied.insert(rid, all.into_iter().collect());
        }
        Ok(Placed {
            made: made.into_values().collect(),
            changed: changed.iter().map(i64::to_string).collect(),
            applied,
        })
    }

    /// The lab events that left the lab day `a` and are hidden with it, by the correction `hid`: those that left
    /// later, or all of them where it isn't said to hide only those on it then
    pub fn hidden_with(&self, a: i64, hid: i64, only: bool) -> impl Iterator<Item = i64> {
        let left = self.left.get(&a).into_iter().flatten();
        left.filter(move |&&(_, rid)| !(only && rid < hid))
            .map(|&(i, _)| i)
    }

    /// Each result's new time; and in a lab event's details, where each row is found if its result isn't on the lab
    /// event's day
    fn results(&mut self, records: &mut Records, work: &mut Work) -> Result<(), LogicError> {
        let points: Vec<At> = self.times.keys().copied().collect();
        for x in points {
            let of = self
                .of
                .get(&x)
                .filter(|of| !of.is_empty())
                .or_else(|| self.bare.get(&x));
            let of = of.map_or(&[][..], |of| of);
            work.spend(of.len())?;
            // the first of those fixed latest
            let mut last: Option<(i64, &Rc<Fix>)> = None;
            for &i in of {
                if let Some(f) = self.by.get(&i)
                    && last.is_none_or(|(_, had)| f.id > had.id)
                {
                    last = Some((i, f));
                }
            }
            let Some((i, f)) = last else { continue };
            if self.row_edit(x) > f.id {
                continue;
            }
            let t = self.times.get(&x).map_or("", String::as_str);
            let new = self.t.get(&i).map_or("", String::as_str);
            work.read(t.len() + self.base(i).len() + new.len())?;
            work.copy(moved_length(t, new))?;
            let t = moved(t, self.base(i), new, &f.zone);
            let rid = f.id;
            self.times.insert(x, t);
            self.moved.insert(x, rid);
        }
        for event in &mut records.events {
            if &*event.kind != "labitem" || !self.ev.contains_key(&event.id) {
                continue;
            }
            let id = event.id.to_string();
            let Some(Value::Object(d)) = records.details.get(&id) else {
                continue;
            };
            let Some(Value::Array(rows)) = d.get("rows") else {
                continue;
            };
            work.spend(rows.len())?;
            let on = self.t.get(&event.id).map_or("", String::as_str);
            let imp = imp_of(event);
            // one a day, in the order the days were met
            let mut came: IndexMap<String, Value> = IndexMap::new();
            let import = weight(&imp);
            let mut at: Vec<Value> = Vec::with_capacity(rows.len());
            for j in 0..rows.len() {
                let x = self.row.get(&(event.id, j));
                let t = x.and_then(|x| self.times.get(x));
                let Some(t) = t.filter(|t| day(t) != day(on)) else {
                    at.push(Value::Null);
                    continue;
                };
                // twice: where the row came in, and what the event says was folded into it
                work.copy(import.saturating_add(t.len()).saturating_mul(2))?;
                let pair = vec![imp.clone(), text(t)];
                came.insert(day(t).to_owned(), Value::Array(pair.clone()));
                at.push(Value::Array(pair));
            }
            if came.is_empty() {
                continue;
            }
            if let Some(Value::Object(d)) = records.details.get_mut(&id) {
                d.insert(ROWS_FROM, Value::Array(at));
            }
            let mut folded = match event.rest.get(FOLDED) {
                Some(Value::Array(folded)) => folded.clone(),
                _ => Vec::new(),
            };
            folded.extend(came.into_values());
            event.rest.insert(FOLDED, Value::Array(folded));
        }
        Ok(())
    }

    /// Once what's hidden and merged is settled: the results' new times in their series, and the lab day each is on
    /// where there are two that day. `into`: each one merged in, to the one it's in; `hides`: each lab event hidden,
    /// to the correction that did; `apart`, `linked`: the person's answers about pairs.
    pub fn mark(
        &self,
        records: &mut Records,
        into: &HashMap<i64, i64>,
        hides: &HashMap<i64, i64>,
        answers: &Answers,
        ctx: &Ctx,
        work: &mut Work,
    ) -> Result<(), LogicError> {
        let mut up: HashMap<i64, i64> = HashMap::new();
        for (key, d) in records.details.iter() {
            let Value::Object(d) = d else { continue };
            let (Some(Value::Str(kind)), Some(Value::Array(ids))) = (d.get("type"), d.get("ids"))
            else {
                continue;
            };
            let Ok(day) = key.as_str().parse() else {
                continue;
            };
            if kind == "labday" {
                up.extend(ids.iter().filter_map(id_of).map(|i| (i, day)));
            }
        }
        // each result's lab day; 0: all its reports hidden
        let mut on: IndexMap<At, Option<i64>> = IndexMap::new();
        for &x in self.times.keys() {
            let paired = self.of.get(&x);
            let of = paired
                .filter(|of| !of.is_empty())
                .or_else(|| self.bare.get(&x));
            let of = of.map_or(&[][..], |of| of);
            work.spend(of.len())?;
            let shown = of
                .iter()
                .map(|i| into.get(i).copied().unwrap_or(*i))
                .find(|i| records.details.contains_key(&i.to_string()));
            let day = match (paired, shown) {
                (Some(_), Some(i)) => up.get(&i).copied(),
                (Some(_), None) => (!of.is_empty()).then_some(0),
                (None, shown) => shown,
            };
            on.insert(x, day);
        }
        let out = self.copies(records, &on, hides, answers, ctx, work)?;
        let touched: HashSet<i64> = self
            .moved
            .keys()
            .filter_map(|x| on.get(x).copied().flatten())
            .filter(|&d| d != 0)
            .collect();
        let time = |x: &At| self.times.get(x).map_or("", String::as_str);
        let on_day = |d: Option<i64>| d.filter(|&d| d != 0);
        let days: HashSet<&str> = on
            .iter()
            .filter(|(_, d)| d.is_some_and(|d| touched.contains(&d)))
            .map(|(x, _)| day(time(x)))
            .collect();
        // each day's lab days: one's results are its own without a mark
        let mut there: HashMap<&str, HashSet<i64>> = HashMap::new();
        for (x, &d) in &on {
            let Some(d) = on_day(d) else { continue };
            let lab = self.t.get(&d).map_or("", String::as_str);
            there.entry(day(lab)).or_default().insert(d);
            there.entry(day(time(x))).or_default().insert(d);
        }
        let on: HashMap<At, i64> = on
            .iter()
            .filter_map(|(x, d)| {
                let d = (*d)?;
                let two = || there.get(day(time(x))).is_some_and(|days| days.len() > 1);
                (days.contains(day(time(x))) && (d == 0 || two())).then_some((*x, d))
            })
            .collect();
        let series: BTreeSet<(usize, bool)> = self
            .moved
            .keys()
            .chain(on.keys())
            .chain(&out)
            .map(|&(n, txt, _)| (n, txt))
            .collect();
        for (n, txt) in series {
            if let Some(series) = records.labs.get_mut(n) {
                self.rewrite(series, n, txt, &on, &out);
            }
        }
        let emptied: HashSet<usize> = out
            .iter()
            .map(|&(n, _, _)| n)
            .filter(|&n| {
                records
                    .labs
                    .get(n)
                    .is_some_and(|s| s.points.is_empty() && !truthy(s.rest.get("txt")))
            })
            .collect();
        if !emptied.is_empty() {
            let mut n = 0;
            records.labs.retain(|_| {
                n += 1;
                !emptied.contains(&(n - 1))
            });
        }
        Ok(())
    }

    /// One list of a series with its results at their new times, its marks with them
    fn rewrite(
        &self,
        series: &mut Series,
        n: usize,
        txt: bool,
        on: &HashMap<At, i64>,
        out: &HashSet<At>,
    ) {
        let items: Vec<Item> = if txt {
            match series.rest.get("txt") {
                Some(Value::Array(texts)) => texts.iter().cloned().map(Item::Words).collect(),
                _ => return,
            }
        } else {
            std::mem::take(&mut series.points)
                .into_iter()
                .map(Item::Number)
                .collect()
        };
        let all = items.len();
        let marks = object(series.rest.get(EDITED_DAY));
        let mut got = Vec::with_capacity(all);
        for (k, mut item) in items.into_iter().enumerate() {
            let x = (n, txt, k);
            if out.contains(&x) {
                continue;
            }
            let mut mark = marks.get(&mark_name(txt, k)).cloned();
            if let (Some(&rid), Some(t)) = (self.moved.get(&x), self.times.get(&x)) {
                let first = match &mark {
                    Some(Value::Object(m)) if truthy(mark.as_ref()) => text_of(m.get("t")),
                    _ => item.time(),
                };
                let mut new = Map::new();
                new.insert("id", int(rid));
                new.insert("was", text(day(&first)));
                new.insert("t", text(&first));
                mark = Some(Value::Object(new));
                item.set_time(t);
            }
            got.push((item, mark, on.get(&x).map(|&d| int(d))));
        }
        got.sort_by_cached_key(|(item, _, _)| item.time());
        if !txt && got.len() < all {
            series.rest.insert("n", int(got.len() as i64));
        }
        let (marked, drawn): (Vec<_>, Vec<_>) = got
            .iter()
            .enumerate()
            .map(|(k, (_, mark, on))| ((k, mark.clone()), (k, on.clone())))
            .unzip();
        for (name, new) in [(EDITED_DAY, marked), (ON_DRAW, drawn)] {
            let had = object(series.rest.get(name));
            let mut map: Map = had
                .iter()
                .filter(|(key, _)| key.as_str().starts_with('t') != txt)
                .map(|(key, v)| (key.as_str().to_owned(), v.clone()))
                .collect();
            for (k, value) in new {
                let value = value.filter(|v| match v {
                    Value::Null => false,
                    Value::Object(o) => !o.is_empty(),
                    _ => true,
                });
                if let Some(value) = value {
                    map.insert(mark_name(txt, k), value);
                }
            }
            if map.is_empty() {
                series.rest.remove(name);
            } else {
                series.rest.insert(name, Value::Object(map));
            }
        }
        let mut texts = Vec::new();
        for (item, _, _) in got {
            match item {
                Item::Number(point) => series.points.push(point),
                Item::Words(value) => texts.push(value),
            }
        }
        if txt {
            series.rest.insert("txt", Value::Array(texts));
        }
    }

    /// The results, in lab events hidden before a date was fixed, that are exact copies of one it moved from another
    /// source, and of none left there: one result, shown on the day fixed
    fn copies(
        &self,
        records: &Records,
        on: &IndexMap<At, Option<i64>>,
        hides: &HashMap<i64, i64>,
        answers: &Answers,
        ctx: &Ctx,
        work: &mut Work,
    ) -> Result<HashSet<At>, LogicError> {
        type Same = (bool, String, String, String, String);
        let imp = |series: &Series| same_key(series.rest.get("imp").unwrap_or(&Value::Null));
        // by what is the same: those shown, and those hidden
        let mut by: IndexMap<Same, Copies> = IndexMap::new();
        for &x in self.of.keys() {
            let (n, txt, k) = x;
            let Some(series) = records.labs.get(n) else {
                continue;
            };
            let (time, said) = if txt {
                let item = match series.rest.get("txt") {
                    Some(Value::Array(texts)) => texts.get(k),
                    _ => None,
                };
                let Some(Value::Array(p)) = item else {
                    continue;
                };
                let time = p.first().map_or_else(String::new, py_str);
                (time, join_words(&text_of(p.get(1))))
            } else {
                let Some(p) = series.points.get(k) else {
                    continue;
                };
                let number = match p.rest.get(1) {
                    Some(v @ (Value::Int(_) | Value::Float(_) | Value::Decimal(..))) => same_key(v),
                    _ => String::new(),
                };
                let shown = text_of(p.rest.get(5));
                (p.t.to_string(), format!("{number}\x1f{}", strip(&shown)))
            };
            let unit = match &series.unit {
                Some(unit) => unit.to_string(),
                None => text_of(series.rest.get("unit")),
            };
            let hidden = on.get(&x) == Some(&Some(0));
            work.copy(series.name.len() + unit.len() + time.len() + said.len())?;
            let name = series.name.to_string();
            let lists = by.entry((txt, name, unit, time, said)).or_default();
            if hidden {
                lists.off.push(x);
            } else {
                lists.seen.push(x);
            }
        }
        let mut out = HashSet::new();
        for Copies { seen, off } in by.values() {
            for &x in off {
                let (n, txt, k) = x;
                let of = self.of.get(&x).map_or(&[][..], |of| of);
                let hid = of.iter().filter_map(|i| hides.get(i)).min();
                let Some(&hid) = hid else { continue };
                let Some(series) = records.labs.get(n) else {
                    continue;
                };
                if self.moved.contains_key(&x) {
                    continue;
                }
                let own = series_texts(series).saturating_add(result_texts(series, txt, k));
                work.read(own)?;
                if !txt && let Some(key) = result_key(series, k, false) {
                    let import = series.rest.get("imp").and_then(id_of);
                    if answers.linked.contains(&key)
                        || answers.linked.contains(&with_imp(&key, import))
                    {
                        continue;
                    }
                }
                work.spend(of.len() + seen.len())?;
                // each pair reads both series' texts and both results'
                let bytes = seen.iter().map(|&(m, txt, j)| {
                    let theirs = records.labs.get(m).map_or(0, |theirs| {
                        series_texts(theirs).saturating_add(result_texts(theirs, txt, j))
                    });
                    own.saturating_add(theirs)
                });
                work.read(bytes.fold(0, usize::saturating_add))?;
                let one: Vec<At> = seen
                    .iter()
                    .copied()
                    .filter(|&y| {
                        records.labs.get(y.0).is_some_and(|theirs| {
                            imp(theirs) != imp(series)
                                && one((series, x), (theirs, y), &answers.apart, ctx)
                        })
                    })
                    .collect();
                if !one.is_empty()
                    && one
                        .iter()
                        .all(|y| self.moved.get(y).copied().unwrap_or_default() > hid)
                {
                    out.insert(x);
                }
            }
        }
        Ok(out)
    }
}

/// Results that are the same: those shown, and those in lab events hidden
#[derive(Default)]
struct Copies {
    seen: Vec<At>,
    off: Vec<At>,
}

/// What the person answered about pairs of results
pub(super) struct Answers {
    /// The pairs said not to be the same result
    pub apart: BTreeSet<String>,
    /// The keys of the results said to be the same as another
    pub linked: BTreeSet<String>,
}

/// A lab day with the lab days merged into it, and the lab events listed there and imported there
struct Group<'a> {
    a: i64,
    items: &'a [i64],
    natives: &'a [i64],
    merged: &'a [i64],
}

/// A result in one of a series' lists
enum Item {
    Number(Point),
    Words(Value),
}

impl Item {
    fn time(&self) -> String {
        match self {
            Item::Number(point) => point.t.to_string(),
            Item::Words(Value::Array(items)) => items.first().map_or_else(String::new, py_str),
            Item::Words(_) => String::new(),
        }
    }

    fn set_time(&mut self, t: &str) {
        match self {
            Item::Number(point) => point.t = t.into(),
            Item::Words(Value::Array(items)) => {
                if let Some(first) = items.first_mut() {
                    *first = text(t);
                }
            }
            Item::Words(_) => {}
        }
    }
}

/// A result's name in its series' marks
pub(super) fn mark_name(txt: bool, k: usize) -> String {
    if txt { format!("t{k}") } else { k.to_string() }
}

fn result_key(series: &Series, k: usize, txt: bool) -> Option<String> {
    let field = if txt { Field::Texts } else { Field::Numbers };
    points::key(series, &points::at(series, k, field)?).ok()
}

/// Whether two copies are one result
fn one(a: (&Series, At), b: (&Series, At), apart: &BTreeSet<String>, ctx: &Ctx) -> bool {
    let ((sa, (_, txt, ka)), (sb, (_, _, kb))) = (a, b);
    if !txt {
        let (Some(x), Some(y)) = (sa.points.get(ka), sb.points.get(kb)) else {
            return false;
        };
        if !agree(&said(x), &said(y)) {
            return false;
        }
    }
    if apart.is_empty() {
        return true;
    }
    let (Some(x), Some(y)) = (result_key(sa, ka, txt), result_key(sb, kb, txt)) else {
        return true;
    };
    let import = |s: &Series| s.rest.get("imp").and_then(id_of);
    let (x, y) = keys_for(&x, import(sa), &y, import(sb));
    !apart.contains(&pair_hash(ctx.pepper, &x, &y))
}

/// A lab day made up, listed under its own key
pub(super) fn lab_day(id: i64, imp: Value, t: Value, ident: &'static str) -> Event {
    let mut body = Map::new();
    body.insert("id", int(id));
    body.insert("k", text("lab"));
    body.insert("imp", imp);
    body.insert("t", t);
    body.insert("title", Value::Str(lab_day_title(0, "")));
    body.insert("sub", text(""));
    body.insert("synthetic", Value::Bool(true));
    body.insert(
        ident,
        Value::Array(vec![Value::Str(format!("result_day_day:{id}"))]),
    );
    Event::read(body, &mut Unread::default())
}
