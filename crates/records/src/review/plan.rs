//! What an import would add: which of its records the profile already has, which of those their source says something
//! new of, and what is left to save. Nothing here saves; [`Dups`] says what saving would do.

mod apart;
mod changed;
mod compose;
mod dups;
mod held;
mod report;
mod resent;
mod source;
mod store;
mod trim;
mod words;

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::json::Value;
use pycompat::text::{decimal, join_words, lower};

pub use self::apart::row_record;
pub use self::compose::{Composed, compose};
pub use self::dups::{Changed, Dups, Entry, Places, Rewrite, Update};
pub use self::held::{held_by, withdrawn};
pub use self::report::{report, samples, summarise};
pub use self::source::{Renamed, dated, named, own_keys, record_key, row_version, stable_source};
pub use self::store::Store;
pub use self::trim::{adds_anything, trim};
use self::words::*;
use crate::error::{Limit, LogicError};
use crate::snapshot::records::Map;

/// Looks at stored results and records that don't come one for each row of the upload or of the profile, at most
const LOOKS: usize = 4_000_000;

/// What has been looked at, held to [`LOOKS`]
#[derive(Default)]
struct Looks(usize);

impl Looks {
    fn spend(&mut self, n: usize) -> Result<(), LogicError> {
        self.0 = self.0.saturating_add(n);
        match self.0 <= LOOKS {
            true => Ok(()),
            false => Err(LogicError::TooMuch(Limit::Review)),
        }
    }
}

/// What says which series of the profile the results of one of the upload are compared with
#[derive(Clone, PartialEq, Eq, Hash)]
enum Of {
    Apart(Ids, Ids),
    Renamed(Ids),
    Keyed(String),
    Named(String, String),
}

/// What the profile has of one series: what its results say, and as what they read
struct Had {
    points: HashMap<String, Said>,
    texts: HashSet<String>,
    text_reads: HashSet<Reading>,
    times: HashSet<String>,
    point_reads: HashSet<Reading>,
}

impl Had {
    fn of(points: &[Value], texts: &[Value]) -> Had {
        let mut by: HashMap<String, Said> = HashMap::new();
        for p in points {
            by.entry(point_id(p)).or_default().add(p);
        }
        Had {
            points: by,
            texts: texts.iter().map(text_id).collect(),
            text_reads: texts.iter().flat_map(text_read).collect(),
            times: points
                .iter()
                .filter_map(|p| items(p).first().map(|t| pstr(Some(t))))
                .collect(),
            point_reads: points.iter().flat_map(point_read).collect(),
        }
    }
}

/// The profile's series a series of the upload is compared with, and those it may be sent again of
type Compared = (Of, Option<Ids>);

/// The profile's series of each key the upload asks about, each list made and paid for once
type Keyed<'a> = HashMap<&'a str, Ids>;

/// Which series here a series of the upload is held against; none where nothing here can have its results
fn compared<'a>(
    store: &Store<'_>,
    apart: &apart::Apart,
    by_name: &HashMap<(String, String), Vec<usize>>,
    keyed: &mut Keyed<'a>,
    (i, s): (usize, &'a Map),
    looks: &mut Looks,
) -> Result<Option<Compared>, LogicError> {
    let key = key_of(s);
    let old = match key {
        Some(key) if !store.series_keyed(key).is_empty() => Some(match keyed.get(key) {
            Some(ids) => ids.clone(),
            None => {
                let ids: Ids = store.series_keyed(key).iter().copied().collect();
                looks.spend(ids.len())?;
                keyed.insert(key, ids.clone());
                ids
            }
        }),
        _ => None,
    };
    if let Some(moved) = apart.moved.get(&i) {
        let (ids, said_in) = moved.asked();
        return Ok((!said_in.is_empty()).then_some((Of::Apart(ids, said_in), old)));
    }
    let renamed = apart.renamed.get(&i);
    if let Some(ids) = renamed.filter(|_| key.is_some() && old.is_none()) {
        return Ok(Some((Of::Renamed(ids.clone()), None)));
    }
    if let Some(key) = key {
        return Ok(old.map(|old| (Of::Keyed(key.to_owned()), Some(old))));
    }
    let named = (pstr(s.get("name")), pstr(s.get("unit")));
    Ok(by_name
        .contains_key(&named)
        .then_some((Of::Named(named.0, named.1), None)))
}

/// The results of a series of the upload that are here, and what saving it keeps of them
fn series(dups: &mut Dups, i: usize, s: &Map, had: &Had, new: impl Fn(u8, usize) -> bool) {
    let points = list(s.get("pts"));
    let texts = list(s.get("txt"));
    let here: BTreeSet<usize> = (0..points.len())
        .filter(|&n| {
            points
                .get(n)
                .is_some_and(|p| had.points.contains_key(&point_id(p)) && new(0, n))
        })
        .collect();
    let said: BTreeMap<usize, &'static str> = here
        .iter()
        .filter_map(|&n| {
            let p = points.get(n)?;
            Some((n, had.points.get(&point_id(p))?.brings(p)?))
        })
        .collect();
    let copies: BTreeSet<usize> = said.keys().copied().collect();
    let mut same: BTreeSet<usize> = here.difference(&copies).copied().collect();
    // a text result here that a point reads as is that result
    for (n, p) in points.iter().enumerate() {
        if !here.contains(&n)
            && new(0, n)
            && !had.texts.is_empty()
            && (had.texts.contains(&point_id(p))
                || point_read(p).iter().any(|r| had.text_reads.contains(r)))
        {
            same.insert(n);
        }
    }
    dups.points.insert(i, same);
    dups.copies.insert(i, copies);
    dups.brings.insert(i, said);
    let texts_here = texts
        .iter()
        .enumerate()
        .filter(|&(n, t)| {
            let id = text_id(t);
            new(1, n)
                && (had.texts.contains(&id)
                    || had.points.contains_key(&id)
                    || text_read(t).iter().any(|r| had.point_reads.contains(r)))
        })
        .map(|(n, _)| n)
        .collect();
    dups.txt.insert(i, texts_here);
    if points.is_empty() && texts.is_empty() {
        dups.series.insert(i);
    }
}

/// Those of a series' results that may be a result here sent again: saying something else of their range and flag, or
/// at the time of a result here with another value
fn sent_again(s: &Map, had: &Had, new: impl Fn(usize) -> bool, series: Ids) -> Option<resent::Old> {
    let points = list(s.get("pts"));
    let mut here = BTreeSet::new();
    let mut other = BTreeSet::new();
    for (n, p) in points.iter().enumerate() {
        match had.points.get(&point_id(p)) {
            Some(said) if new(n) => {
                here.insert(n);
                if !said.only(&copied_id(&said_of(p))) {
                    other.insert(n);
                }
            }
            _ => {}
        }
    }
    for (n, p) in points.iter().enumerate() {
        let first = items(p).first();
        if !here.contains(&n) && first.is_some_and(|t| had.times.contains(&pstr(Some(t)))) {
            here.insert(n);
            other.insert(n);
        }
    }
    (!here.is_empty()).then_some(resent::Old {
        series,
        here,
        other,
    })
}

/// The duplicates in `data`, an upload of the importer `fmt`: what [`trim`] leaves out. An upload's records whose
/// plain source key another source's record holds here are keyed by their source first, in place. `whole`: the records
/// the upload's rows are in, where they aren't its own (a sync's), and `source` then its connection's server.
pub fn find(
    store: &Store<'_>,
    fmt: &str,
    data: &mut Value,
    whole: Option<&Value>,
    source: Option<&str>,
) -> Result<Dups, LogicError> {
    let mut looks = Looks::default();
    if whole.is_none() {
        source::own_keys(store, data, None)?;
    }
    let data = &*data;
    let mut dups = Dups::default();
    events(store, fmt, data, &mut dups);

    let labs = list(get(data, "labs"));
    let old_series = match maps(get(data, "labs")).any(|s| key_of(s).is_none()) {
        true => store.keyless_series(fmt),
        false => Vec::new(),
    };
    let mut by_name: HashMap<(String, String), Vec<usize>> = HashMap::new();
    for (at, s) in old_series.iter().enumerate() {
        let named = (pstr(s.body.get("name")), pstr(s.body.get("unit")));
        by_name.entry(named).or_default().push(at);
    }
    let apart = apart::Apart::of(store, fmt, labs, &mut looks)?;
    let (another, records_here) =
        apart::anothers(store, whole.unwrap_or(data), labs, &apart, &mut looks)?;

    // what is here of a series, read once however many of the upload's share it
    let mut read: HashMap<Of, Rc<Had>> = HashMap::new();
    let mut olds: BTreeMap<usize, resent::Old> = BTreeMap::new();
    let mut keyed = Keyed::new();
    for (i, s) in labs.iter().enumerate() {
        let Value::Object(s) = s else { continue };
        let asked = compared(store, &apart, &by_name, &mut keyed, (i, s), &mut looks)?;
        let Some((of, old_ids)) = asked else {
            continue;
        };
        let had = match read.get(&of) {
            Some(had) => had.clone(),
            None => {
                let (points, texts) = match &of {
                    Of::Apart(ids, said_in) => {
                        let found = apart.put_together(ids, said_in);
                        looks.spend(ids.len() + said_in.len() + found.0.len() + found.1.len())?;
                        found
                    }
                    Of::Renamed(ids) => store.series_points(ids),
                    Of::Keyed(key) => store.series_points(store.series_keyed(key)),
                    Of::Named(name, unit) => {
                        let same = by_name.get(&(name.clone(), unit.clone()));
                        let same: Vec<&store::Keyless> = same
                            .into_iter()
                            .flatten()
                            .filter_map(|&at| old_series.get(at))
                            .collect();
                        let points = same.iter().flat_map(|s| s.points.iter().cloned());
                        let texts = same.iter().flat_map(|s| list(s.body.get("txt")));
                        (points.collect(), texts.cloned().collect())
                    }
                };
                let had = Rc::new(Had::of(&points, &texts));
                read.insert(of, had.clone());
                had
            }
        };
        let new = |text: u8, n: usize| !another.contains_key(&(i, text, n));
        series(&mut dups, i, s, &had, new);
        if let Some(ids) = old_ids
            && let Some(old) = sent_again(s, &had, |n| new(0, n), ids)
        {
            olds.insert(i, old);
        }
    }

    let old_meta = store.metas();
    let old_meta = meta_lists(&old_meta);
    for (path, entries) in data.as_map().map(meta_lists).unwrap_or_default() {
        let have: HashSet<String> = old_meta
            .get(&path)
            .into_iter()
            .flat_map(|items| items.iter())
            .map(entry_id)
            .collect();
        let here = entries.iter().enumerate().filter(|(_, x)| {
            have.contains(&entry_id(x)) || entry_before(x).is_some_and(|k| have.contains(&k))
        });
        let here = here.map(|(n, _)| n).collect();
        dups.meta.insert(path, here);
    }

    if whole.is_none() {
        dups.placed = another;
        for (event, row) in records_here {
            dups.known.entry(event).or_default().insert(row);
        }
    }
    resent::same_records(store, data, &mut dups, &olds, whole, source, &mut looks)?;
    settle(store, data, &mut dups, &BTreeSet::new(), &Places::new());
    dups.changed = changed::changed(store, data, &dups, &mut looks)?;
    Ok(dups)
}

/// The upload's events that are here: by their source key, else by what they say
fn events(store: &Store<'_>, fmt: &str, data: &Value, dups: &mut Dups) {
    let mut keyed = IndexMap::new();
    let mut keyless = Vec::new();
    for e in maps(get(data, "events")) {
        match key_of(e) {
            Some(key) => {
                keyed.insert(pstr(e.get("id")), key);
            }
            None => keyless.push(e),
        }
    }
    for (id, key) in &keyed {
        if store.has_event(key) {
            dups.events.insert(id.clone());
        }
    }
    for id in source::others(store, data, &keyed, &dups.events) {
        dups.events.remove(&id);
    }
    if keyless.is_empty() {
        return;
    }
    let seen: HashSet<String> = store.keyless_events(fmt).iter().map(body_canon).collect();
    for e in keyless {
        if seen.contains(&body_canon(e)) {
            dups.events.insert(pstr(e.get("id")));
        }
    }
}

/// `{lab day's event id: [its result events' ids]}`
fn lab_days(data: &Value) -> IndexMap<String, Vec<String>> {
    let mut out = IndexMap::new();
    let details = get(data, "details").and_then(Value::as_map);
    for (k, d) in details.into_iter().flat_map(Map::iter) {
        if let Some(Value::Str(kind)) = get(d, "type")
            && kind == "labday"
            && let Some(Value::Array(ids)) = get(d, "ids")
        {
            let ids = ids.iter().map(|i| pstr(Some(i))).collect();
            out.insert(k.as_str().to_owned(), ids);
        }
    }
    out
}

/// A visit's vitals: readings that have no row of their own
fn vital(series: &Value) -> bool {
    matches!(get(series, "panel"), Some(Value::Str(p)) if p == "Vitals")
}

/// Result `n` of series `i`, a copy of one already here, left out after all: a duplicate
pub fn leave_out(dups: &mut Dups, i: usize, n: usize) {
    let Some(copies) = dups.copies.get_mut(&i) else {
        return;
    };
    if !copies.remove(&n) {
        return;
    }
    if let Some(brings) = dups.brings.get_mut(&i) {
        brings.remove(&n);
    }
    if let Some(at) = dups.at.get_mut(&i) {
        at.remove(&n);
    }
    dups.points.entry(i).or_default().insert(n);
}

/// What is kept of the results already here, and the rows and lab days that go with them. Each copy comes with its own
/// row, and that row's event and lab day with it; a copy the upload gives no row is left out. `kept` and `anyway`:
/// events and results kept anyway.
fn settle(
    store: &Store<'_>,
    data: &Value,
    dups: &mut Dups,
    kept: &BTreeSet<String>,
    anyway: &Places,
) {
    let upload = UploadRows::of(data);
    let mut drawer = upload.drawer(store.ctx);
    let labs = list(get(data, "labs"));
    dups.at = BTreeMap::new();
    // a result event new to the profile keeps no row that's a record here
    let held = get(data, "details");
    for (event, rows) in &dups.known {
        if kept.contains(event) || dups.events.contains(event) || dups.rows.contains_key(event) {
            continue;
        }
        let count = list(
            held.and_then(|h| get(h, event))
                .and_then(|d| get(d, "rows")),
        )
        .len();
        let left: BTreeSet<usize> = (0..count).filter(|r| !rows.contains(r)).collect();
        match left.is_empty() {
            true => {
                dups.events.insert(event.clone());
            }
            false => {
                dups.rows.insert(event.clone(), left);
            }
        }
    }
    // a result event whose rows are updated in place isn't added again for a copy's row
    let updated: HashSet<String> = dups
        .updates
        .values()
        .flat_map(BTreeMap::values)
        .flatten()
        .filter_map(|u| u.at.as_ref().map(|at| at.0.clone()))
        .collect();
    let copies = dups.copies.iter().chain(anyway.iter());
    let copies: Vec<(usize, BTreeSet<usize>)> = copies.map(|(&i, ns)| (i, ns.clone())).collect();
    for (i, ns) in copies {
        let Some(s) = labs.get(i) else { continue };
        let series = drawer.series(s);
        for n in ns {
            let row = list(get(s, "pts"))
                .get(n)
                .and_then(|p| drawer.row(&series, p));
            match row {
                Some(row) if !updated.contains(&row.0) => {
                    if dups.events.contains(&row.0) || dups.rows.contains_key(&row.0) {
                        dups.rows.entry(row.0.clone()).or_default().insert(row.1);
                    }
                    dups.events.remove(&row.0);
                    dups.at.entry(i).or_default().insert(n, row);
                }
                _ if !vital(s) => leave_out(dups, i, n),
                _ => {}
            }
        }
    }
    new_with_rows(labs, dups, &mut drawer);
    settle_lab_days(data, dups, kept);
    with_rows(labs, dups, &mut drawer);
}

/// A result new to the profile is kept with its row: where its event is a duplicate, the event is kept with that row
fn new_with_rows(labs: &[Value], dups: &mut Dups, drawer: &mut UploadDrawer<'_>) {
    for (i, s) in labs.iter().enumerate() {
        if !matches!(s, Value::Object(_)) {
            continue;
        }
        let mut here: BTreeSet<usize> = BTreeSet::new();
        here.extend(dups.points.get(&i).into_iter().flatten());
        here.extend(dups.copies.get(&i).into_iter().flatten());
        here.extend(dups.updates.get(&i).into_iter().flat_map(BTreeMap::keys));
        let texts = dups.txt.get(&i).cloned().unwrap_or_default();
        let series = drawer.series(s);
        for (text, field, drop) in [(0, "pts", &here), (1, "txt", &texts)] {
            for (n, p) in list(get(s, field)).iter().enumerate() {
                if drop.contains(&n) {
                    continue;
                }
                let placed = dups.placed.get(&(i, text, n)).cloned().flatten();
                let Some(row) = placed.or_else(|| drawer.row(&series, p)) else {
                    continue;
                };
                if dups.events.contains(&row.0) || dups.rows.contains_key(&row.0) {
                    dups.events.remove(&row.0);
                    dups.rows.entry(row.0).or_default().insert(row.1);
                }
            }
        }
    }
}

/// A result already here whose row in the upload is kept is kept with it, a copy, so the row reads its own result
fn with_rows(labs: &[Value], dups: &mut Dups, drawer: &mut UploadDrawer<'_>) {
    let points: Vec<(usize, Vec<usize>)> = dups
        .points
        .iter()
        .map(|(&i, ns)| (i, ns.iter().copied().collect()))
        .collect();
    for (i, ns) in points {
        let Some(s) = labs.get(i) else { continue };
        let series = drawer.series(s);
        for n in ns {
            let row = list(get(s, "pts"))
                .get(n)
                .and_then(|p| drawer.row(&series, p));
            let Some(row) = row else { continue };
            let held = dups
                .rows
                .get(&row.0)
                .is_none_or(|rows| rows.contains(&row.1));
            if !dups.events.contains(&row.0) && held {
                if let Some(points) = dups.points.get_mut(&i) {
                    points.remove(&n);
                }
                dups.copies.entry(i).or_default().insert(n);
                dups.brings.entry(i).or_default().insert(n, "row");
                dups.at.entry(i).or_default().insert(n, row);
            }
        }
    }
}

/// A lab day goes with its results: kept while any is kept, dropped when all are
fn settle_lab_days(data: &Value, dups: &mut Dups, kept: &BTreeSet<String>) {
    for (day, ids) in lab_days(data) {
        if ids.is_empty() {
            continue;
        }
        if ids.iter().all(|i| dups.events.contains(i)) {
            if !kept.contains(&day) {
                dups.events.insert(day);
            }
        } else {
            dups.events.remove(&day);
        }
    }
}

/// A ref's number: digits only, of any script
fn number(text: &str) -> Option<usize> {
    let mut all = text.chars().map(decimal).peekable();
    all.peek()?;
    all.try_fold(0usize, |n, d| {
        d.map(|d| n.saturating_mul(10).saturating_add(d.into()))
    })
}

/// The digits of a ref's part, as `\d{1,9}` takes them
fn digits(text: &str) -> Option<usize> {
    let short = (1..=9).contains(&text.chars().count());
    short.then(|| number(text)).flatten()
}

/// `<series>-<point>`
fn result_ref(text: &str) -> Option<(usize, usize)> {
    let (i, n) = text.split_once('-')?;
    Some((digits(i)?, digits(n)?))
}

/// The ticks that leave a change out, or take one: "x:..." and "u:r..."
fn tick(dups: &mut Dups, r: &str) {
    let entry = r.strip_prefix("x:").and_then(|r| r.rsplit_once('#'));
    if let Some((path, n)) = entry
        && let Some(n) = number(n)
    {
        if let Some(ns) = dups.changed.meta.get_mut(path) {
            ns.remove(&n);
        }
        dups.changed.entries.shift_remove(&(path.to_owned(), n));
        return;
    }
    let left = r.strip_prefix("x:r").and_then(result_ref);
    if let Some((i, n)) = left
        && let Some(us) = dups.updates.get_mut(&i).and_then(|of| of.remove(&n))
    {
        dups.points.entry(i).or_default().insert(n);
        dups.older.entry(i).or_default().insert(n, us);
        return;
    }
    let taken = r.strip_prefix("u:r").and_then(result_ref);
    if let Some((i, n)) = taken
        && let Some(us) = dups.older.get_mut(&i).and_then(|of| of.remove(&n))
    {
        if let Some(points) = dups.points.get_mut(&i) {
            points.remove(&n);
        }
        dups.updates.entry(i).or_default().insert(n, us);
    } else if let Some(event) = r.strip_prefix("x:") {
        dups.changed.events.remove(event);
        dups.changed.rows.shift_remove(event);
    }
}

/// `dups` less what was ticked: refs "e:<event id>" and "s:<series index>" of duplicates to save anyway; "x:<event
/// id>" and "x:<path>#<index>" of changes to leave out, "x:r<series>-<point>" of a result to leave as it is, and
/// "u:r<series>-<point>" of one to update although the upload's is the older.
pub fn keep(store: &Store<'_>, data: &Value, dups: &Dups, refs: &[&str]) -> Dups {
    let mut dups = dups.clone();
    let refs: BTreeSet<&str> = refs.iter().copied().collect();
    for r in &refs {
        tick(&mut dups, r);
    }
    let mut kept: BTreeSet<String> = refs
        .iter()
        .filter_map(|r| r.strip_prefix("e:"))
        .map(str::to_owned)
        .collect();
    for (day, ids) in lab_days(data) {
        if kept.contains(&day) {
            kept.extend(ids); // a lab day kept keeps its results
        } else if ids.iter().any(|i| kept.contains(i)) {
            kept.insert(day); // a result kept keeps its day
        }
    }
    for event in &kept {
        dups.events.remove(event);
        dups.rows.shift_remove(event); // kept whole, every row
    }
    // each row's result with it: a text result, and one updated in place, is added with its row
    if !kept.is_empty() {
        let labs = list(get(data, "labs"));
        let upload = UploadRows::of(data);
        let mut drawer = upload.drawer(store.ctx);
        let mut in_kept = |i: usize, field: &str, n: usize| {
            let Some(s) = labs.get(i) else { return false };
            let series = drawer.series(s);
            let row = list(get(s, field))
                .get(n)
                .and_then(|p| drawer.row(&series, p));
            row.is_some_and(|row| kept.contains(&row.0))
        };
        for (&i, ns) in &mut dups.txt {
            ns.retain(|&n| !in_kept(i, "txt", n));
        }
        for (&i, us) in &mut dups.updates {
            us.retain(|&n, _| !in_kept(i, "pts", n));
        }
    }
    let mut anyway = Places::new();
    for r in &refs {
        if let Some(i) = r.strip_prefix("s:")
            && let Some(i) = number(i)
        {
            anyway.insert(i, dups.points.remove(&i).unwrap_or_default());
            dups.txt.remove(&i);
            dups.series.remove(&i);
        }
    }
    settle(store, data, &mut dups, &kept, &anyway);
    dups
}

/// How many of the upload's results update a result here in place
pub fn updates(dups: &Dups) -> usize {
    dups.updates.values().map(BTreeMap::len).sum()
}

/// How many of the upload's records update one here in place
pub fn changes(dups: &Dups) -> usize {
    let meta: usize = dups.changed.meta.values().map(BTreeSet::len).sum();
    dups.changed.events.len() + meta
}

/// The name lab-aliases.json gives a test, else its own, as two are compared
fn test_name(store: &Store<'_>, name: &str) -> String {
    let canon = store.ctx.shelf.labs.canonical(name, "");
    let shown = canon.filter(|c| !c.is_empty()).unwrap_or(name);
    join_words(&lower(shown))
}
