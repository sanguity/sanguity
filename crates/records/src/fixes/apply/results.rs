//! A lab result's own day fixed: its point moves, and its drawer row with it into a lab event and lab day on that day

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Value, py_str};
use pycompat::text::{decimal, first, strip};

use super::shift::{move_day, result_shift, shifted};
use super::{
    Work, detail_of, id_of, int, object, rd_entry, same_key, set, text, texts, weight, weight_of,
};
use crate::base::names::{EDITED_DAY, IDENT, ROWS_FROM};
use crate::calc::units::{self, text_of, truthy};
use crate::error::LogicError;
use crate::fixes::draws::{
    SYNTH_BASE, lab_day, mark_name, pick_rows, point_texts, series_texts, time_in,
};
use crate::labs::points;
use crate::labs::same::Held;
use crate::labs::same::drawer::{Drawer, Place};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Point, Records};
use crate::snapshot::rows::EditRow;

/// Where a result goes: its new day as written, and how far its correction moves it
#[derive(Clone)]
struct To {
    day: String,
    by: (i64, i64),
}

/// The time of the event a result is in, moved as far as it, onto its day as written
fn moved_to(t: &str, to: &To) -> String {
    let shifted = shifted(t, to.by.0, to.by.1);
    move_day(shifted.as_deref().unwrap_or(t), &to.day)
}

/// A result moved: its series, the list it was, what it was, where it goes and by which correction
struct Move {
    series: usize,
    was: Vec<Value>,
    to: To,
    edit: i64,
}

/// A result's list as it stands
enum Item {
    Number(Point),
    Words(Value),
}

impl Item {
    fn list(&self) -> Value {
        match self {
            Item::Number(point) => point.clone().write(),
            Item::Words(value) => value.clone(),
        }
    }

    fn sort_key(&self) -> String {
        match self {
            Item::Number(point) => point.t.to_string(),
            Item::Words(Value::Array(items)) => items.first().map_or_else(String::new, py_str),
            Item::Words(_) => String::new(),
        }
    }
}

/// Move each fixed result in its series
fn move_points(
    records: &mut Records,
    wanted: &HashMap<&str, (i64, (i64, i64))>,
    work: &mut Work,
) -> Result<Vec<Move>, LogicError> {
    let mut moves = Vec::new();
    for (n, series) in records.labs.iter_mut().enumerate() {
        if truthy(series.rest.get("watch")) {
            continue;
        }
        let head = series_texts(series);
        let old = object(series.rest.get(EDITED_DAY));
        let (mut numbers, mut words) = (false, false);
        let mut added = Map::new();
        for txt in [false, true] {
            let items: Vec<Item> = match (txt, series.rest.get("txt")) {
                (false, _) => series.points.iter().cloned().map(Item::Number).collect(),
                (true, Some(Value::Array(texts))) => {
                    texts.iter().cloned().map(Item::Words).collect()
                }
                (true, _) => continue,
            };
            let mut pairs = Vec::with_capacity(items.len());
            let mut moved = false;
            for (k, mut item) in items.into_iter().enumerate() {
                work.spend(1)?;
                let bytes = match &item {
                    Item::Number(point) => point_texts(point),
                    Item::Words(value) => texts(value),
                };
                work.read(head.saturating_add(bytes))?;
                let mut mark = old.get(&mark_name(txt, k)).cloned();
                if let Value::Array(was) = item.list()
                    && let Some(at) = was.first().map(py_str)
                    && let Ok(key) = points::key(series, &Value::Array(was.clone()))
                    && let Some(&(edit, by)) = wanted.get(key.as_str())
                    && let Some(new) = shifted(&at, by.0, by.1)
                {
                    let to = To {
                        day: first(&new, 10).to_owned(),
                        by,
                    };
                    match &mut item {
                        Item::Number(point) => point.t = new.into(),
                        Item::Words(Value::Array(items)) => {
                            if let Some(first) = items.first_mut() {
                                *first = Value::Str(new);
                            }
                        }
                        Item::Words(_) => {}
                    }
                    let mut said = Map::new();
                    said.insert("id", int(edit));
                    said.insert("was", text(first(&at, 10)));
                    said.insert("t", text(&at));
                    mark = Some(Value::Object(said));
                    moves.push(Move {
                        series: n,
                        was,
                        to,
                        edit,
                    });
                    moved = true;
                }
                pairs.push((item, mark));
            }
            if !moved {
                continue;
            }
            pairs.sort_by_cached_key(|(item, _)| item.sort_key());
            let mut texts = Vec::new();
            if !txt {
                series.points.clear();
            }
            for (k, (item, mark)) in pairs.into_iter().enumerate() {
                if let Some(mark) = mark.filter(|m| *m != Value::Null) {
                    added.insert(mark_name(txt, k), mark);
                }
                match item {
                    Item::Number(point) => series.points.push(point),
                    Item::Words(value) => texts.push(value),
                }
            }
            if txt {
                series.rest.insert("txt", Value::Array(texts));
            }
            *(if txt { &mut words } else { &mut numbers }) = true;
        }
        if numbers || words {
            let mut marks: Map = old
                .iter()
                .filter(|(key, _)| {
                    !(if key.as_str().starts_with('t') {
                        words
                    } else {
                        numbers
                    })
                })
                .map(|(key, v)| (key.as_str().to_owned(), v.clone()))
                .collect();
            for (key, mark) in added.into_iter() {
                marks.insert(key.as_str().to_owned(), mark);
            }
            series.rest.insert(EDITED_DAY, Value::Object(marks));
        }
    }
    Ok(moves)
}

/// The rows of each lab event that show a result moved, each with where it goes and by which correction
type RowMoves = IndexMap<i64, IndexMap<usize, (To, i64)>>;

fn row_moves(
    records: &Records,
    moves: &[Move],
    places: &HashMap<i64, usize>,
    ctx: &Ctx,
    work: &mut Work,
) -> Result<RowMoves, LogicError> {
    let mut drawer = Drawer::of(records, ctx);
    let time_of = |id: i64| {
        let event = places.get(&id).and_then(|&at| records.events.get(at));
        event.map_or(Cow::Borrowed(""), time_in)
    };
    let mut out = RowMoves::new();
    for one in moves {
        let Some(series) = records.labs.get(one.series) else {
            continue;
        };
        let was = one.was.iter().map(texts);
        work.read(was.fold(series_texts(series), usize::saturating_add))?;
        let canon = units::canon(series, &ctx.shelf.labs);
        let held = Held::list(&one.was);
        let (named, alike) = drawer.every_row_of(series, &canon, &held);
        work.spend(1 + named.len() + alike.len())?;
        let rows: Vec<Place> = match (named.is_empty(), alike.len()) {
            (false, _) => named,
            (true, 1) => alike,
            _ => Vec::new(),
        };
        let time = text_of(one.was.first());
        for (event, row) in pick_rows(rows, series, &time, &records.details, &time_of, work)? {
            out.entry(event)
                .or_default()
                .insert(row, (one.to.clone(), one.edit));
        }
    }
    Ok(out)
}

/// Whether a subtitle only counts results
fn counts_results(sub: &str) -> bool {
    let sub = strip(sub);
    let words = sub.trim_start_matches(|c| decimal(c).is_some());
    words.len() < sub.len() && matches!(words, " result" | " results")
}

/// The subtitle and the count of flagged results of a lab event that holds `details`' rows
fn recount(event: &mut Event, details: &Map) {
    let rows = match details.get("rows") {
        Some(Value::Array(rows)) => rows.as_slice(),
        _ => &[],
    };
    if matches!(event.rest.get("sub"), Some(Value::Str(sub)) if counts_results(sub)) {
        let n = rows.len();
        let plural = if n == 1 { "" } else { "s" };
        event
            .rest
            .insert("sub", Value::Str(format!("{n} result{plural}")));
    }
    let flagged = rows
        .iter()
        .filter(|row| matches!(row, Value::Array(c) if truthy(c.get(4))))
        .count();
    if flagged == 0 {
        event.rest.remove("abn");
    } else {
        event.rest.insert("abn", int(flagged as i64));
    }
}

/// A lab event's details with these of its rows alone
fn slice(details: &Map, rows: &[usize], work: &mut Work) -> Result<Map, LogicError> {
    let all = match details.get("rows") {
        Some(Value::Array(all)) => all.as_slice(),
        _ => &[],
    };
    let pick = |items: &[Value]| -> Vec<Value> {
        rows.iter().filter_map(|&i| items.get(i).cloned()).collect()
    };
    let own = ["rows", "keys", ROWS_FROM, "fixed", "series"];
    let mut out = Map::new();
    for (key, value) in details.iter() {
        if !own.contains(&key.as_str()) {
            work.copy(key.as_str().len().saturating_add(weight(value)))?;
            out.insert(key.as_str().to_owned(), value.clone());
        }
    }
    for &row in rows {
        work.copy(all.get(row).map_or(0, weight))?;
    }
    let kept = pick(all);
    let names: HashSet<&str> = kept
        .iter()
        .filter_map(|row| match row {
            Value::Array(cells) => match cells.first() {
                Some(Value::Str(name)) => Some(name.as_str()),
                _ => None,
            },
            _ => None,
        })
        .collect();
    work.spend(details.len() + kept.len())?;
    // each slice keeps what the details say of its tests, each counted before it is copied
    let mut mine = Map::new();
    if let Some(Value::Object(fixed)) = details.get("fixed") {
        work.spend(fixed.len())?;
        for (key, value) in fixed.iter() {
            work.read(key.as_str().len())?;
            if names.contains(key.as_str()) {
                work.copy(key.as_str().len().saturating_add(weight(value)))?;
                mine.insert(key.as_str().to_owned(), value.clone());
            }
        }
    }
    out.insert("rows", Value::Array(kept));
    for field in ["keys", ROWS_FROM] {
        if let Some(Value::Array(items)) = details.get(field)
            && items.len() == all.len()
        {
            out.insert(field, Value::Array(pick(items)));
        }
    }
    if !mine.is_empty() {
        out.insert("fixed", Value::Object(mine));
    }
    Ok(out)
}

/// A lab day's list of lab events
fn list_of(details: &mut Map, id: i64) -> Option<&mut Vec<Value>> {
    match details.get_mut(&id.to_string()) {
        Some(Value::Object(d)) => match d.get_mut("ids") {
            Some(Value::Array(ids)) => Some(ids),
            _ => None,
        },
        _ => None,
    }
}

fn imp_of(event: &Event) -> Value {
    event.get("imp").map_or(Value::Null, |v| v.into_owned())
}

fn time_of(event: &Event) -> String {
    text_of(event.get("t").as_deref())
}

/// The events as rows are moved between them
struct Places<'a> {
    records: &'a mut Records,
    /// Each event's place in the list, by its id
    places: HashMap<i64, usize>,
    /// Each lab event's lab day
    parent: HashMap<i64, i64>,
    /// The lab days of each import and day
    days_of: HashMap<(String, String), Vec<i64>>,
}

impl<'a> Places<'a> {
    fn of(records: &'a mut Records) -> Places<'a> {
        let mut places = HashMap::new();
        let mut parent = HashMap::new();
        let mut days_of: HashMap<(String, String), Vec<i64>> = HashMap::new();
        for (at, event) in records.events.iter().enumerate() {
            places.insert(event.id, at);
            if &*event.kind != "lab" {
                continue;
            }
            let day = first(&time_of(event), 10).to_owned();
            let key = (same_key(&imp_of(event)), day);
            days_of.entry(key).or_default().push(event.id);
            if let Some(Value::Object(d)) = detail_of(&records.details, event.id)
                && let Some(Value::Array(ids)) = d.get("ids")
            {
                for id in ids.iter().filter_map(id_of) {
                    parent.entry(id).or_insert(event.id);
                }
            }
        }
        Places {
            records,
            places,
            parent,
            days_of,
        }
    }

    fn event(&mut self, id: i64) -> Option<&mut Event> {
        let at = *self.places.get(&id)?;
        self.records.events.get_mut(at)
    }

    /// An id no event has, from `from` on
    fn fresh(&self, from: i64, work: &mut Work) -> Result<i64, LogicError> {
        let mut id = from;
        while self.places.contains_key(&id) {
            work.spend(1)?;
            id = id.saturating_add(2);
        }
        Ok(id)
    }

    fn add(&mut self, event: Event, details: Map) {
        self.places.insert(event.id, self.records.events.len());
        let id = event.id.to_string();
        self.records.events.push(event);
        self.records.details.insert(id, Value::Object(details));
    }

    /// The first lab day of an import on a day, made up where there is none
    fn lab_day(
        &mut self,
        imp: &Value,
        day: &str,
        t: Value,
        edit: i64,
        work: &mut Work,
    ) -> Result<i64, LogicError> {
        work.read(texts(imp))?;
        let key = (same_key(imp), day.to_owned());
        if let Some(&there) = self.days_of.get(&key).and_then(|days| days.first()) {
            return Ok(there);
        }
        let from = SYNTH_BASE.saturating_add(edit.saturating_mul(2));
        let id = self.fresh(from, work)?;
        work.copy(weight(imp).saturating_add(weight(&t)))?;
        let mut details = Map::new();
        details.insert("type", text("labday"));
        details.insert("ids", Value::Array(Vec::new()));
        self.add(lab_day(id, imp.clone(), t, IDENT), details);
        self.days_of.entry(key).or_default().push(id);
        Ok(id)
    }

    /// A lab day lists a lab event
    fn list(&mut self, day: i64, item: i64, work: &mut Work) -> Result<(), LogicError> {
        // one with no list is given one, so that what moved there is still shown
        if list_of(&mut self.records.details, day).is_none() {
            let mut details = object(detail_of(&self.records.details, day));
            if details.is_empty() {
                details.insert("type", text("labday"));
            }
            details.insert("ids", Value::Array(Vec::new()));
            let details = Value::Object(details);
            self.records.details.insert(day.to_string(), details);
        }
        if let Some(ids) = list_of(&mut self.records.details, day) {
            work.spend(ids.len())?;
            if !ids.iter().any(|id| id_of(id) == Some(item)) {
                ids.push(int(item));
            }
        }
        Ok(())
    }
}

/// A lab event all of whose moved rows leave it as one: its import, the day it was on, where it goes
struct Whole {
    imp: Value,
    to: To,
    edits: BTreeSet<i64>,
}

/// A lab event split off another
struct Split {
    id: i64,
    imp: Value,
    day: String,
    t: String,
    edits: BTreeSet<i64>,
}

/// What moving the rows leaves for the lab days
#[derive(Default)]
struct Moved {
    whole: IndexMap<i64, Whole>,
    split_off: Vec<Split>,
    /// Each correction, to the events it changed
    events: HashMap<i64, Vec<i64>>,
    any: bool,
}

/// Move the rows within their lab events, splitting one whose rows go to several days
fn move_rows(
    places: &mut Places,
    rows: RowMoves,
    days: &mut BTreeSet<String>,
    split: &mut HashMap<i64, i64>,
    work: &mut Work,
) -> Result<Moved, LogicError> {
    let mut out = Moved::default();
    for (id, moves) in rows {
        let details = match detail_of(&places.records.details, id) {
            Some(Value::Object(d)) if matches!(d.get("rows"), Some(Value::Array(_))) => d.clone(),
            _ => continue,
        };
        let count = match details.get("rows") {
            Some(Value::Array(rows)) => rows.len(),
            _ => 0,
        };
        work.spend(count)?;
        let parent = places.parent.get(&id).copied();
        let Some(event) = places.event(id) else {
            continue;
        };
        let (was, imp) = (time_of(event), imp_of(event));
        let old_day = first(&was, 10).to_owned();
        // each new day's rows and corrections, and where the first of them goes
        let mut by_day: BTreeMap<String, (To, BTreeSet<usize>, BTreeSet<i64>)> = BTreeMap::new();
        for (&row, (to, edit)) in &moves {
            let there = by_day
                .entry(to.day.clone())
                .or_insert_with(|| (to.clone(), BTreeSet::new(), BTreeSet::new()));
            there.1.insert(row);
            there.2.insert(*edit);
        }
        let keep: Vec<usize> = (0..count).filter(|i| !moves.contains_key(i)).collect();
        let together = keep.is_empty() && by_day.len() == 1;
        for (n, (day, (to, rows, edits))) in by_day.into_iter().enumerate() {
            let rows: Vec<usize> = rows.into_iter().collect();
            if keep.is_empty() && n == 0 {
                // the lab event itself takes the first day's rows, and all of them where they go together
                let sliced = if together {
                    None
                } else {
                    Some(slice(&details, &rows, work)?)
                };
                if let Some(event) = places.event(id) {
                    set(event, "t", Value::Str(moved_to(&was, &to)));
                    if let Some(sliced) = &sliced {
                        recount(event, sliced);
                    }
                }
                if let Some(sliced) = sliced {
                    places
                        .records
                        .details
                        .insert(id.to_string(), Value::Object(sliced));
                }
                out.any = true;
                if day != old_day {
                    let whole = Whole {
                        imp: imp.clone(),
                        to,
                        edits,
                    };
                    out.whole.insert(id, whole);
                } else {
                    for edit in edits {
                        let changed = out.events.entry(edit).or_default();
                        changed.extend(parent);
                        changed.push(id);
                    }
                }
                continue;
            }
            let lowest = edits.first().copied().unwrap_or_default();
            let from = SYNTH_BASE.saturating_add(lowest.saturating_mul(2).saturating_add(1));
            let new_id = places.fresh(from, work)?;
            // the new one's import and time, said apart from its event too
            let said = weight(&imp).saturating_add(was.len().saturating_mul(2));
            work.copy(said)?;
            let sliced = slice(&details, &rows, work)?;
            let Some(old) = places.event(id) else {
                continue;
            };
            work.copy(weight_of(old))?;
            let mut new = old.clone();
            for key in ["key", "orig", IDENT] {
                new.rest.remove(key);
            }
            new.id = new_id;
            let t = moved_to(&was, &to);
            set(&mut new, "t", text(&t));
            new.rest.insert("synthetic", Value::Bool(true));
            let ident = Value::Str(format!("result_day:{new_id}"));
            new.rest.insert(IDENT, Value::Array(vec![ident]));
            recount(&mut new, &sliced);
            work.spend(new.rest.len())?;
            places.add(new, sliced);
            split.insert(new_id, id);
            out.split_off.push(Split {
                id: new_id,
                imp: imp.clone(),
                day,
                t,
                edits,
            });
            out.any = true;
        }
        if !keep.is_empty() {
            let sliced = slice(&details, &keep, work)?;
            if let Some(event) = places.event(id) {
                recount(event, &sliced);
            }
            places
                .records
                .details
                .insert(id.to_string(), Value::Object(sliced));
            if let Some(parent) = parent {
                days.insert(parent.to_string());
            }
        }
    }
    Ok(out)
}

/// The lab days whose lab events all go to one day that has none go there with them
fn move_days(
    places: &mut Places,
    moved: &Moved,
    days: &mut BTreeSet<String>,
    work: &mut Work,
) -> Result<HashSet<i64>, LogicError> {
    let mut targets: IndexMap<i64, Vec<&To>> = IndexMap::new();
    for (id, whole) in &moved.whole {
        if let Some(&day) = places.parent.get(id) {
            targets.entry(day).or_default().push(&whole.to);
        }
    }
    let mut out = HashSet::new();
    for (day, items) in targets {
        let Some(Value::Object(d)) = detail_of(&places.records.details, day) else {
            continue;
        };
        let Some(Value::Array(ids)) = d.get("ids") else {
            continue;
        };
        work.spend(ids.len())?;
        let listed = ids
            .iter()
            .filter(|id| id_of(id).is_some_and(|id| places.places.contains_key(&id)))
            .count();
        let new: HashSet<&str> = items.iter().map(|to| to.day.as_str()).collect();
        let Some(&to) = items.first() else { continue };
        let Some(event) = places.event(day) else {
            continue;
        };
        let (imp, was) = (same_key(&imp_of(event)), time_of(event));
        let there = (imp.clone(), to.day.clone());
        if new.len() != 1
            || items.len() != listed
            || places.days_of.get(&there).is_some_and(|d| !d.is_empty())
        {
            continue;
        }
        if let Some(event) = places.event(day) {
            set(event, "t", Value::Str(moved_to(&was, to)));
        }
        if let Some(old) = places.days_of.get_mut(&(imp, first(&was, 10).to_owned())) {
            work.spend(old.len())?;
            old.retain(|&d| d != day);
        }
        places.days_of.entry(there).or_default().push(day);
        days.insert(day.to_string());
        out.insert(day);
    }
    Ok(out)
}

/// Each lab event that went to another day, and each split off, listed by a lab day there
fn relist(
    places: &mut Places,
    moved: &mut Moved,
    days: &mut BTreeSet<String>,
    work: &mut Work,
) -> Result<(), LogicError> {
    let whole_days = move_days(places, moved, days, work)?;
    let mut emptied = BTreeSet::new();
    for (&id, whole) in &moved.whole {
        let old = places.parent.get(&id).copied();
        let target = match old.filter(|d| whole_days.contains(d)) {
            Some(same) => same,
            None => {
                if let Some(old) = old
                    && let Some(ids) = list_of(&mut places.records.details, old)
                {
                    work.spend(ids.len())?;
                    ids.retain(|i| id_of(i) != Some(id));
                    days.insert(old.to_string());
                    if ids.is_empty() {
                        emptied.insert(old);
                    }
                }
                let t = places.event(id).map_or_else(String::new, |e| time_of(e));
                let lowest = whole.edits.first().copied().unwrap_or_default();
                let target = places.lab_day(&whole.imp, &whole.to.day, text(&t), lowest, work)?;
                places.list(target, id, work)?;
                days.insert(target.to_string());
                target
            }
        };
        for &edit in &whole.edits {
            moved.events.entry(edit).or_default().extend([target, id]);
        }
    }
    for one in &moved.split_off {
        let lowest = one.edits.first().copied().unwrap_or_default();
        let target = places.lab_day(&one.imp, &one.day, text(&one.t), lowest, work)?;
        places.list(target, one.id, work)?;
        days.insert(target.to_string());
        for &edit in &one.edits {
            moved
                .events
                .entry(edit)
                .or_default()
                .extend([target, one.id]);
        }
    }
    // one a result moved or kept there is in stays
    emptied.retain(|&d| list_of(&mut places.records.details, d).is_some_and(|ids| ids.is_empty()));
    if !emptied.is_empty() {
        places.records.remove_events(&emptied);
    }
    Ok(())
}

/// Apply the corrections of results' days, before any correction of an event. `days`: the lab days whose lists change;
/// `split`: filled with each lab event made here, to the one its rows were in. Answers their entries in the list, and
/// whether any event's time changed.
pub(super) fn apply_result_days(
    records: &mut Records,
    rows: &[&EditRow],
    days: &mut BTreeSet<String>,
    split: &mut HashMap<i64, i64>,
    users: &HashMap<i64, &str>,
    ctx: &Ctx,
    work: &mut Work,
) -> Result<(Vec<Map>, bool), LogicError> {
    let mut wanted: HashMap<&str, (i64, (i64, i64))> = HashMap::new();
    let mut bad = HashSet::new();
    let values: Vec<Map> = rows.iter().map(|row| object(row.value.as_ref())).collect();
    for (row, value) in rows.iter().zip(&values) {
        match result_shift(value) {
            Ok(by) => {
                wanted.insert(&row.target_key, (row.id, by));
            }
            Err(_) => {
                bad.insert(row.id);
            }
        }
    }
    let mut listed = Vec::new();
    for (row, value) in rows.iter().zip(&values) {
        if bad.contains(&row.id) {
            listed.push(rd_entry(row, value, Vec::new(), false, users));
        }
    }
    if wanted.is_empty() {
        return Ok((listed, false));
    }
    let moves = move_points(records, &wanted, work)?;
    let found: HashSet<i64> = moves.iter().map(|m| m.edit).collect();
    if found.is_empty() {
        let all = rows.iter().zip(&values);
        let listed = all.map(|(row, value)| rd_entry(row, value, Vec::new(), false, users));
        return Ok((listed.collect(), false));
    }
    let mut places = Places::of(records);
    let rows_moved = row_moves(places.records, &moves, &places.places, ctx, work)?;
    let mut moved = move_rows(&mut places, rows_moved, days, split, work)?;
    relist(&mut places, &mut moved, days, work)?;
    for (row, value) in rows.iter().zip(&values) {
        if bad.contains(&row.id) {
            continue;
        }
        let hits = moved.events.get(&row.id).into_iter().flatten();
        let hits: IndexSet<i64> = hits.copied().collect();
        work.spend(hits.len())?;
        let ids = hits.into_iter().collect();
        listed.push(rd_entry(row, value, ids, found.contains(&row.id), users));
    }
    Ok((listed, moved.any))
}
