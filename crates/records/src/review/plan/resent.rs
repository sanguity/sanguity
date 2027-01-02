//! A result here sent again by its source saying something else of it: the same record, updated in place

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use pycompat::json::Value;
use pycompat::text::strip;

use super::apart::row_record;
use super::source::{record_key, row_age, row_version, server, source_of};
use super::store::{Store, Stored};
use super::words::*;
use super::{Dups, Looks, Update};
use crate::error::LogicError;
use crate::labs::same::drawer::Drawer;
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::unread::Unread;

/// What is here of one series of the upload
pub(super) struct Old {
    /// Its series here, sorted
    pub(super) series: Ids,
    /// The points here at their time and value, or at the time of one with another value
    pub(super) here: BTreeSet<usize>,
    /// Those saying something else than a copy here, or at the time of one with another value
    pub(super) other: BTreeSet<usize>,
}

/// A row and the record it is
type Record = (Option<String>, Option<String>);

/// An upload's row of a point and the record that row is, by series and point
type Wanted = BTreeMap<(usize, usize), ((String, usize), Record)>;

/// The results here by a group of series and a time: each with its id, series, import and point
type ByTime = BTreeMap<(usize, String), Vec<(i64, i64, i64, Value)>>;

/// One result here, with its row
struct Candidate {
    result: i64,
    series: i64,
    point: Value,
    at: (i64, usize),
    id: String,
    says: String,
    taken: bool,
}

/// The results here that an upload's may be sent again of, by the record its row is
#[derive(Default)]
struct Pool {
    by_said: HashMap<String, Vec<usize>>,
    by_series: HashMap<usize, Vec<usize>>,
    open: Vec<usize>,
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Which {
    Own,
    Bare,
    Item,
}

type PoolKey = (usize, String, Which, Option<String>);

fn says(p: &Value) -> String {
    format!("{}\u{1e}{}", point_id(p), copied_id(&said_of(p)))
}

/// Whether two results are of one source, by the result events they are in
fn same_lab_source(sent: &Map, here: &Value, base: Option<&str>, also: Option<&str>) -> bool {
    let a = source_of(sent, None);
    let empty = Map::new();
    let b = source_of(object_of(here).unwrap_or(&empty), base);
    a.is_empty() || b.is_empty() || b == a || b == server(also.unwrap_or_default())
}

/// Whether a result has a range and a flag where its drawer row does, and none where it has none
fn as_row(q: &Value, row: &[Value]) -> bool {
    let filled = |v: Option<&Value>| match v {
        Some(Value::Null) | None => false,
        value => !strip(&pstr(value)).is_empty(),
    };
    let said = said_of(q);
    let ranged = said.lo != Value::Null || said.hi != Value::Null;
    (ranged, filled(items(q).get(4))) == (filled(row.get(3)), filled(row.get(4)))
}

/// Events here as the drawer reads them
fn records_of(events: &[Stored<'_>]) -> Records {
    let mut records = Records::default();
    for e in events {
        let mut event = object_of(e.body()).cloned().unwrap_or_default();
        event.insert("id", int_value(e.id));
        event.insert("imp", int_value(e.import));
        records
            .events
            .push(Event::read(event, &mut Unread::default()));
        records.details.insert(e.id.to_string(), e.detail().clone());
    }
    records
}

/// A stored series as the drawer asks about it, with the import of one of its results
fn stored_header(store: &Store<'_>, series: i64, import: i64) -> Header {
    let mut body = store
        .series_of(series)
        .map(|s| s.body.clone())
        .unwrap_or_default();
    body.insert("imp", int_value(import));
    header(store.ctx, &body)
}

/// What the upload's results to look for are, and in what rows
struct Upload<'a> {
    labs: &'a [Value],
    events: HashMap<String, &'a Map>,
    /// The group of series here of each series asked about, by its index
    group: BTreeMap<usize, usize>,
    want: Wanted,
}

impl Upload<'_> {
    fn point(&self, i: usize, n: usize) -> &Value {
        let s = self.labs.get(i);
        s.and_then(|s| list(get(s, "pts")).get(n))
            .unwrap_or(&Value::Null)
    }

    fn when(&self, i: usize, n: usize) -> Option<(usize, String)> {
        let t = items(self.point(i, n)).first()?;
        Some((*self.group.get(&i)?, pstr(Some(t))))
    }
}

/// The points asked about that have a row naming a record
fn wanted(
    store: &Store<'_>,
    labs: &[Value],
    src: &Value,
    dups: &Dups,
    olds: &BTreeMap<usize, Old>,
    whole: bool,
) -> Wanted {
    let upload = UploadRows::of(src);
    let mut drawer = upload.drawer(store.ctx);
    let events: HashMap<String, &Map> = maps(get(src, "events"))
        .filter(|e| e.get("id").is_some())
        .map(|e| (pstr(e.get("id")), e))
        .collect();
    let details = get(src, "details");
    let mut want = Wanted::new();
    for (&i, old) in olds {
        let Some(s) = labs.get(i) else { continue };
        let series = drawer.series(s);
        for &n in &old.here {
            let point = list(get(s, "pts")).get(n).unwrap_or(&Value::Null);
            let Some(row) = drawer.row(&series, point) else {
                continue;
            };
            let key = events.get(&row.0).and_then(|e| e.get("key"));
            let detail = details.and_then(|d| get(d, &row.0)).unwrap_or(&Value::Null);
            let rec = row_record(key, detail, row.1);
            let named = rec.1.is_some() || rec.0.as_deref().is_some_and(record_key);
            let asked = old.other.contains(&n)
                || !whole && rec.1.is_some() && !dups.events.contains(&row.0);
            if named && asked {
                want.insert((i, n), (row, rec));
            }
        }
    }
    want
}

/// The results here at each time asked about, and for each (group, point) the series that have it
fn at_times(
    store: &Store<'_>,
    groups: &[&[i64]],
    upload: &Upload<'_>,
) -> (ByTime, HashMap<(usize, String), HashSet<i64>>) {
    let asked: HashSet<(usize, String)> = upload
        .want
        .keys()
        .filter_map(|&(i, n)| upload.when(i, n))
        .collect();
    let wanted: BTreeSet<usize> = asked.iter().map(|(g, _)| *g).collect();
    let mut of: BTreeMap<i64, usize> = BTreeMap::new();
    for &g in &wanted {
        for &id in groups.get(g).copied().unwrap_or_default() {
            of.insert(id, g);
        }
    }
    let mut by_time = ByTime::new();
    let mut has: HashMap<(usize, String), HashSet<i64>> = HashMap::new();
    for (&sid, &g) in &of {
        for (rid, import, q) in store.results(sid) {
            let Some(t) = items(&q).first() else { continue };
            let at = (g, pstr(Some(t)));
            if asked.contains(&at) {
                has.entry((g, point_id(&q))).or_default().insert(sid);
                by_time.entry(at).or_default().push((rid, sid, import, q));
            }
        }
    }
    (by_time, has)
}

/// The events here with the upload's keys, and, where a result's row is under another result event than those, the
/// result events of its import
fn events_here<'a>(store: &Store<'a>, upload: &Upload<'_>, by_time: &ByTime) -> Vec<Stored<'a>> {
    let keys = upload.want.values().filter_map(|(_, rec)| rec.0.as_deref());
    let mut here = store.with_keys(keys);
    let records = records_of(&here);
    let mut rows = Drawer::of(&records, store.ctx);
    let owned: BTreeSet<(usize, String)> = upload
        .want
        .iter()
        .filter(|(_, (_, rec))| rec.1.is_some())
        .filter_map(|(&(i, n), _)| upload.when(i, n))
        .collect();
    let mut away: BTreeSet<i64> = BTreeSet::new();
    let mut headers: HashMap<(i64, i64), Header> = HashMap::new();
    for k in &owned {
        for (_, sid, import, q) in by_time.get(k).into_iter().flatten() {
            let series = headers
                .entry((*sid, *import))
                .or_insert_with(|| stored_header(store, *sid, *import));
            if row_of(&mut rows, series, q).is_none() {
                away.insert(*import);
            }
        }
    }
    if !away.is_empty() {
        let had: HashSet<i64> = here.iter().map(|e| e.id).collect();
        let more = store.lab_items(&away);
        here.extend(more.into_iter().filter(|e| !had.contains(&e.id)));
    }
    here
}

/// The results here by the record the row showing each is, so that each is looked at once however many the upload
/// sends
#[derive(Default)]
struct Pools {
    candidates: Vec<Candidate>,
    pools: HashMap<PoolKey, Pool>,
}

/// A candidate with its group and time
type Placed = (usize, String, usize);

impl Pools {
    fn of(
        store: &Store<'_>,
        upload: &Upload<'_>,
        by_time: &ByTime,
        keyed: &HashMap<i64, Stored<'_>>,
        records: &Records,
    ) -> Pools {
        // what each of a group's series in the upload says, two of them at most
        let mut sent: HashMap<(usize, String), Vec<usize>> = HashMap::new();
        for (&i, &g) in &upload.group {
            let Some(s) = upload.labs.get(i) else {
                continue;
            };
            for q in list(get(s, "pts")).iter().filter(|q| !items(q).is_empty()) {
                let who = sent.entry((g, says(q))).or_default();
                if who.len() < 2 && who.last() != Some(&i) {
                    who.push(i);
                }
            }
        }
        let mut out = Pools::default();
        let mut rows = Drawer::of(records, store.ctx);
        let mut at_row: BTreeMap<(i64, usize), Vec<Placed>> = BTreeMap::new();
        let mut headers: HashMap<(i64, i64), Header> = HashMap::new();
        for ((g, t), results) in by_time {
            for (rid, sid, import, q) in results {
                let series = headers
                    .entry((*sid, *import))
                    .or_insert_with(|| stored_header(store, *sid, *import));
                let Some(at) = row_of(&mut rows, series, q) else {
                    continue;
                };
                let n = out.candidates.len();
                at_row.entry(at).or_default().push((*g, t.clone(), n));
                out.candidates.push(Candidate {
                    result: *rid,
                    series: *sid,
                    point: q.clone(),
                    at,
                    id: point_id(q),
                    says: says(q),
                    taken: false,
                });
            }
        }
        for (at, held) in at_row {
            if let Some(e) = keyed.get(&at.0) {
                out.row(*e, at.1, held, &sent);
            }
        }
        out
    }

    /// The results one row shows, into the pools of the record that row is
    fn row(
        &mut self,
        e: Stored<'_>,
        r: usize,
        mut held: Vec<Placed>,
        sent: &HashMap<(usize, String), Vec<usize>>,
    ) {
        let candidates = &self.candidates;
        let saying = |c: &Placed| candidates.get(c.2).map_or("", |c| c.says.as_str());
        let mut sure = true;
        if held.iter().map(saying).collect::<HashSet<_>>().len() > 1 {
            // two sources' results, one import's now: the one its row says
            let row = list(get(e.detail(), "rows")).get(r).map_or(&[][..], items);
            let told: Vec<Placed> = held
                .iter()
                .filter(|c| candidates.get(c.2).is_some_and(|c| as_row(&c.point, row)))
                .cloned()
                .collect();
            // where it can't be told, only one saying the same is it, and none is updated
            sure = told.iter().map(saying).collect::<HashSet<_>>().len() == 1;
            if sure {
                held = told;
            }
        }
        let (key, own) = row_record(get(e.body(), "key"), e.detail(), r);
        for (g, t, c) in held {
            let Some(candidate) = self.candidates.get(c) else {
                continue;
            };
            let which = match &own {
                Some(own) => [(Which::Own, Some(own.clone())), (Which::Item, key.clone())],
                None => [(Which::Bare, key.clone()), (Which::Item, key.clone())],
            };
            let who = sent
                .get(&(g, candidate.says.clone()))
                .map_or(&[][..], Vec::as_slice);
            for (which, k) in which {
                let pool = self.pools.entry((g, t.clone(), which, k)).or_default();
                pool.by_said
                    .entry(candidate.says.clone())
                    .or_default()
                    .push(c);
                match who {
                    _ if !sure => {}
                    [] => pool.open.push(c),
                    [one] => pool.by_series.entry(*one).or_default().push(c),
                    _ => {}
                }
            }
        }
    }
}

/// What one of the upload's results is sent again of
struct Matching<'a, 'b> {
    store: &'b Store<'a>,
    keyed: HashMap<i64, Stored<'a>>,
    has: HashMap<(usize, String), HashSet<i64>>,
    found: Pools,
    /// (a record here, its source, what is said of it) an upload's result has taken
    given: HashSet<(PoolKey, String, String)>,
    /// A sync's: its connection's server, and that the rows are the whole set's
    source: Option<&'b str>,
    whole: bool,
}

/// The results here that one result sent takes the place of, each with its point, and whether another of the upload's
/// said the same of one first
type Taken = (Vec<(Update, Value)>, bool);

impl Matching<'_, '_> {
    fn take(
        &mut self,
        upload: &Upload<'_>,
        i: usize,
        n: usize,
        looks: &mut Looks,
    ) -> Result<Taken, LogicError> {
        let (mut found, mut twice) = (Vec::new(), false);
        let (Some((row, rec)), Some((g, t))) = (upload.want.get(&(i, n)), upload.when(i, n)) else {
            return Ok((found, twice));
        };
        let p = upload.point(i, n);
        let (said, mine) = (says(p), point_id(p));
        let empty = Map::new();
        let event = upload.events.get(&row.0).copied().unwrap_or(&empty);
        let source = source_of(event, None);
        let kinds: Vec<(Which, Option<String>)> = match &rec.1 {
            Some(own) => vec![
                (Which::Own, Some(own.clone())),
                (Which::Bare, rec.0.clone()),
            ],
            None => vec![(Which::Item, rec.0.clone())],
        };
        for (which, k) in kinds {
            if which != Which::Own && !rec.0.as_deref().is_some_and(record_key) {
                continue;
            }
            let at = (g, t.clone(), which, k);
            let Some(pool) = self.found.pools.get_mut(&at) else {
                continue;
            };
            let taken_as = (at, source.clone(), said.clone());
            if self.given.contains(&taken_as) {
                // another of the upload's says the same of it
                twice = true;
                continue;
            }
            let ask: Vec<usize> = pool
                .by_said
                .get(&said)
                .into_iter()
                .chain([&pool.open])
                .chain(pool.by_series.get(&i))
                .flatten()
                .copied()
                .collect();
            looks.spend(ask.len())?;
            let mut took = false;
            for c in ask {
                let Some(c) = self.found.candidates.get_mut(c) else {
                    continue;
                };
                let elsewhere = c.id != mine
                    && self
                        .has
                        .get(&(g, mine.clone()))
                        .is_some_and(|sids| sids.contains(&c.series));
                let Some(e) = self.keyed.get(&c.at.0).filter(|_| !c.taken && !elsewhere) else {
                    continue;
                };
                let base = self.store.bases.get(&e.import).copied();
                if same_lab_source(event, e.body(), base, self.source) {
                    let update = Update {
                        result: c.result,
                        event: c.at.0,
                        row: c.at.1,
                        at: (!self.whole).then(|| row.clone()),
                    };
                    found.push((update, c.point.clone()));
                    c.taken = true;
                    took = true;
                }
            }
            if took {
                let candidates = &self.found.candidates;
                pool.open
                    .retain(|&c| candidates.get(c).is_some_and(|c| !c.taken));
                self.given.insert(taken_as);
            }
        }
        Ok((found, twice))
    }

    /// Whether what's sent is newer than each result it would take the place of: `Some(true)` where one is older, and
    /// none where neither is known
    fn ages(
        &self,
        upload: &Upload<'_>,
        i: usize,
        n: usize,
        found: &[(Update, Value)],
    ) -> Vec<Option<bool>> {
        let Some((row, rec)) = upload.want.get(&(i, n)) else {
            return Vec::new();
        };
        let event = upload
            .events
            .get(&row.0)
            .copied()
            .cloned()
            .unwrap_or_default();
        let ver = row_version(&Value::Object(event), rec.1.as_deref(), row.1);
        found
            .iter()
            .filter_map(|(u, _)| Some((u, self.keyed.get(&u.event)?)))
            .map(|(u, e)| {
                // a pull's is its source's own as it is now
                if self.whole {
                    return Some(false);
                }
                let own = row_record(get(e.body(), "key"), e.detail(), u.row).1;
                row_age(&ver, &row_version(e.body(), own.as_deref(), u.row))
            })
            .collect()
    }
}

/// What the result sent does: updates the results here it was found to be, or is a duplicate
fn settle_one(
    matching: &Matching<'_, '_>,
    upload: &Upload<'_>,
    dups: &mut Dups,
    (i, n): (usize, usize),
    (found, twice): Taken,
) {
    if found.is_empty() && !twice {
        return;
    }
    if let Some(copies) = dups.copies.get_mut(&i) {
        copies.remove(&n);
    }
    if let Some(brings) = dups.brings.get_mut(&i) {
        brings.remove(&n);
    }
    if let (false, Some((row, _))) = (matching.whole, upload.want.get(&(i, n))) {
        // its row a record here: no result event kept for it
        dups.known.entry(row.0.clone()).or_default().insert(row.1);
    }
    let said = says(upload.point(i, n));
    let Some((_, was)) = found.iter().find(|(_, q)| says(q) != said) else {
        // the same record saying the same: a duplicate
        dups.points.entry(i).or_default().insert(n);
        return;
    };
    // an older version never takes a newer one's place: what's here stays, and the review says so
    let ages = matching.ages(upload, i, n, &found);
    let unsure = ages.contains(&None);
    dups.was
        .entry(i)
        .or_default()
        .insert(n, (was.clone(), unsure));
    let updates: Vec<Update> = found.into_iter().map(|(u, _)| u).collect();
    if ages.contains(&Some(true)) {
        dups.points.entry(i).or_default().insert(n);
        dups.older.entry(i).or_default().insert(n, updates);
        return;
    }
    if let Some(points) = dups.points.get_mut(&i) {
        points.remove(&n);
    }
    dups.updates.entry(i).or_default().insert(n, updates);
}

pub(super) fn same_records(
    store: &Store<'_>,
    data: &Value,
    dups: &mut Dups,
    olds: &BTreeMap<usize, Old>,
    whole: Option<&Value>,
    source: Option<&str>,
    looks: &mut Looks,
) -> Result<(), LogicError> {
    if olds.is_empty() {
        return Ok(());
    }
    let src = whole.unwrap_or(data);
    let labs = list(get(data, "labs"));
    let want = wanted(store, labs, src, dups, olds, whole.is_some());
    if want.is_empty() {
        return Ok(());
    }
    // the series here of each one asked about, as one group for those alike
    let mut groups: Vec<&[i64]> = Vec::new();
    let mut group_at: HashMap<Ids, usize> = HashMap::new();
    let mut group = BTreeMap::new();
    for (&i, old) in olds {
        // one list for those of one key, so the group is the list
        let g = *group_at.entry(old.series.clone()).or_insert_with(|| {
            groups.push(&old.series);
            groups.len() - 1
        });
        group.insert(i, g);
    }
    let upload = Upload {
        labs,
        events: maps(get(src, "events"))
            .filter(|e| e.get("id").is_some())
            .map(|e| (pstr(e.get("id")), e))
            .collect(),
        group,
        want,
    };
    let (by_time, has) = at_times(store, &groups, &upload);
    let here = events_here(store, &upload, &by_time);
    let records = records_of(&here);
    let keyed: HashMap<i64, Stored<'_>> = here.iter().map(|e| (e.id, *e)).collect();
    let found = Pools::of(store, &upload, &by_time, &keyed, &records);
    let mut matching = Matching {
        store,
        keyed,
        has,
        found,
        given: HashSet::new(),
        source,
        whole: whole.is_some(),
    };
    for &(i, n) in upload.want.keys() {
        let taken = matching.take(&upload, i, n, looks)?;
        settle_one(&matching, &upload, dups, (i, n), taken);
    }
    Ok(())
}
