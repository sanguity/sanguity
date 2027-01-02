//! Series the profile saved under another key or name than the upload's, and results told apart by their specimen

use std::collections::hash_map::Entry;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::rc::Rc;

use indexmap::{IndexMap, IndexSet};
use pycompat::json::Value;
use pycompat::text::strip;

use super::source::record_key;
use super::store::{Store, Stored};
use super::words::*;
use super::{Looks, test_name};
use crate::calc::units::truthy;
use crate::error::LogicError;
use crate::keys::names::unit_ident;
use crate::labs::same::Held;
use crate::labs::same::drawer::day;
use crate::snapshot::records::Map;

/// A result's place in an upload: its series, whether a text result, and its index
type At = (usize, u8, usize);

/// A row of an upload's result event
type Row = (String, usize);

/// The series here that may hold the results of one of the upload, told apart by specimen. Those of the upload alike
/// in lab, specimen, unit and own series have the one.
pub(super) struct Moved {
    lab: String,
    specimen: String,
    own: Ids,
    /// The lab's other series in this one's unit
    unit: Ids,
    /// Those in any unit
    all: Ids,
    /// The series whose results, and whose text results, are held against
    asked: (Ids, Ids),
}

impl Moved {
    pub(super) fn asked(&self) -> (Ids, Ids) {
        self.asked.clone()
    }
}

#[derive(Default)]
pub(super) struct Apart {
    /// By the upload's series: those saved under its test's name before lab-aliases.json gave it a code
    pub(super) renamed: HashMap<usize, Ids>,
    pub(super) moved: BTreeMap<usize, Rc<Moved>>,
    /// The results of the series asked about, those at a time one of the upload's has one
    here: HashMap<i64, (i64, Vec<Value>, Vec<Value>)>,
}

/// What a series of the upload has its own series here by
#[derive(PartialEq, Eq, Hash)]
enum Mine<'a> {
    Keyed(&'a str),
    Named(String, String),
}

/// A series' test as the drawer lists it, where it does, and its specimen
type Listed = (Option<String>, String);

/// The listed lab a series is of, by its name as reported, and the specimen that name tells it apart by
fn listed(store: &Store<'_>, s: &Map) -> Listed {
    let names = &store.ctx.shelf.labs;
    let Some(Value::Str(name)) = either(s, "reported", "name") else {
        return (None, String::new());
    };
    let short = name
        .rsplit_once(" (")
        .map_or(name.as_str(), |(short, _)| short);
    for n in [name.as_str(), short] {
        if let Some(base) = names.specimen_base(n) {
            let said = n.rsplit_once(" (").map_or(n, |(_, said)| said);
            return (Some(base.to_owned()), said.trim_end_matches(')').to_owned());
        }
    }
    let lab = [name.as_str(), short]
        .into_iter()
        .find_map(|n| names.canonical(n, "").filter(|c| !c.is_empty()));
    (lab.map(str::to_owned), String::new())
}

/// For each series keyed by a LOINC code that no series here has, those saved under the same test and unit
fn coded_since(
    store: &Store<'_>,
    fmt: &str,
    labs: &[Value],
    looks: &mut Looks,
) -> Result<HashMap<usize, Ids>, LogicError> {
    let coded = |b: &Map| pstr_or(b.get("key")).starts_with("loinc:");
    let fresh: Vec<(usize, &Map, &str)> = labs
        .iter()
        .enumerate()
        .filter_map(|(i, s)| {
            let s = object_of(s)?;
            let key = key_of(s)?;
            match s.get("name") {
                Some(Value::Str(name)) if coded(s) && store.series_keyed(key).is_empty() => {
                    Some((i, s, name.as_str()))
                }
                _ => None,
            }
        })
        .collect();
    if fresh.is_empty() {
        return Ok(HashMap::new());
    }
    let unit = |b: &Map| unit_ident(&pstr_or(b.get("unit")));
    let mut saved: HashMap<(String, String), BTreeSet<i64>> = HashMap::new();
    for s in &store.series {
        if !store.of_format(s.import, fmt) || coded(&s.body) {
            continue;
        }
        for key in ["name", "reported"] {
            if let Some(Value::Str(name)) = s.body.get(key)
                && !name.is_empty()
            {
                let at = (test_name(store, name), unit(&s.body));
                saved.entry(at).or_default().insert(s.id);
            }
        }
    }
    let mut out = HashMap::new();
    // one list for all those of a test and unit
    let mut found: HashMap<(String, String), Ids> = HashMap::new();
    for (i, s, name) in fresh {
        let at = (test_name(store, name), unit(s));
        if let Some(ids) = saved.get(&at) {
            let ids = match found.entry(at) {
                Entry::Occupied(made) => made.get().clone(),
                Entry::Vacant(free) => {
                    looks.spend(ids.len())?;
                    free.insert(ids.iter().copied().collect()).clone()
                }
            };
            out.insert(i, ids);
        }
    }
    Ok(out)
}

impl Apart {
    pub(super) fn of(
        store: &Store<'_>,
        fmt: &str,
        labs: &[Value],
        looks: &mut Looks,
    ) -> Result<Apart, LogicError> {
        let mut apart = Apart {
            renamed: coded_since(store, fmt, labs, looks)?,
            ..Apart::default()
        };
        let of: Vec<(usize, &Map, Listed)> = labs
            .iter()
            .enumerate()
            .filter_map(|(i, s)| object_of(s).map(|s| (i, s, listed(store, s))))
            .collect();
        let told: BTreeSet<&str> = of
            .iter()
            .filter(|(.., (_, specimen))| !specimen.is_empty())
            .filter_map(|(.., (lab, _))| lab.as_deref())
            .collect();
        if told.is_empty() {
            return Ok(apart);
        }
        let mut saved: HashMap<String, Vec<(i64, String, String)>> = HashMap::new();
        let mut named: HashMap<(String, String), BTreeSet<i64>> = HashMap::new();
        for s in &store.series {
            if !store.of_format(s.import, fmt) {
                continue;
            }
            if let (Some(lab), specimen) = listed(store, &s.body) {
                let unit = unit_ident(&pstr_or(s.body.get("unit")));
                saved.entry(lab).or_default().push((s.id, specimen, unit));
            }
            if !truthy(s.body.get("key")) {
                let at = (pstr(s.body.get("name")), pstr(s.body.get("unit")));
                named.entry(at).or_default().insert(s.id);
            }
        }
        let none = Ids::default();
        let mut mine_by: HashMap<Mine<'_>, Ids> = HashMap::new();
        let mut made: HashMap<(&str, &str, String, Ids), Rc<Moved>> = HashMap::new();
        for (i, s, (lab, specimen)) in &of {
            let Some(lab) = lab.as_deref().filter(|lab| told.contains(lab)) else {
                continue;
            };
            let known = key_of(s).map(|key| (key, store.series_keyed(key)));
            let mine = match known {
                Some((key, known)) if !known.is_empty() => mine_by
                    .entry(Mine::Keyed(key))
                    .or_insert_with(|| known.iter().copied().collect())
                    .clone(),
                Some(_) => apart.renamed.get(i).unwrap_or(&none).clone(),
                None => {
                    let at = (pstr(s.get("name")), pstr(s.get("unit")));
                    match named.get(&at) {
                        Some(ids) => mine_by
                            .entry(Mine::Named(at.0, at.1))
                            .or_insert_with(|| ids.iter().copied().collect())
                            .clone(),
                        None => none.clone(),
                    }
                }
            };
            let unit = unit_ident(&pstr_or(s.get("unit")));
            let moved = match made.entry((lab, specimen, unit, mine)) {
                Entry::Occupied(made) => made.get().clone(),
                Entry::Vacant(free) => {
                    let (_, _, unit, mine) = free.key();
                    let all = saved.get(lab).map_or(&[][..], Vec::as_slice);
                    looks.spend(all.len() + mine.len())?;
                    let others = || {
                        all.iter().filter(|(id, said, _)| {
                            mine.binary_search(id).is_err() && (said.is_empty() || said == specimen)
                        })
                    };
                    let same_unit: Ids = others()
                        .filter(|(.., theirs)| {
                            theirs == unit || theirs.is_empty() || unit.is_empty()
                        })
                        .map(|(id, ..)| *id)
                        .collect();
                    let any: Ids = others().map(|(id, ..)| *id).collect();
                    let asked = (
                        mine.iter().chain(same_unit.iter()).copied().collect(),
                        mine.iter().chain(any.iter()).copied().collect(),
                    );
                    let moved = Moved {
                        lab: lab.to_owned(),
                        specimen: specimen.clone(),
                        own: mine.clone(),
                        unit: same_unit,
                        all: any,
                        asked,
                    };
                    free.insert(Rc::new(moved)).clone()
                }
            };
            apart.moved.insert(*i, moved);
        }
        apart.read(store, labs);
        Ok(apart)
    }

    /// Each set of series told apart, once
    fn each(&self) -> impl Iterator<Item = &Moved> {
        let mut seen = HashSet::new();
        let moved = self.moved.values();
        moved.filter_map(move |m| seen.insert(Rc::as_ptr(m)).then_some(&**m))
    }

    /// The results of the series asked about, at the times of those sent
    fn read(&mut self, store: &Store<'_>, labs: &[Value]) {
        let asked: BTreeSet<i64> = self
            .each()
            .flat_map(|m| m.own.iter().chain(m.all.iter()).copied())
            .collect();
        let times: HashSet<String> = self
            .moved
            .keys()
            .filter_map(|&i| labs.get(i))
            .flat_map(|s| ["pts", "txt"].map(|field| list(get(s, field))))
            .flatten()
            .filter_map(|x| items(x).first().map(|t| pstr(Some(t))))
            .collect();
        let timed = |x: &Value| {
            items(x)
                .first()
                .is_none_or(|t| times.contains(&pstr(Some(t))))
        };
        for id in asked {
            let Some(series) = store.series_of(id) else {
                continue;
            };
            let points = match times.is_empty() {
                true => Vec::new(),
                false => store
                    .results(id)
                    .map(|r| r.2)
                    .filter(|p| timed(p))
                    .collect(),
            };
            let texts = store
                .texts(id)
                .iter()
                .filter(|t| timed(t))
                .cloned()
                .collect();
            self.here.insert(id, (series.import, points, texts));
        }
    }

    /// The results of the series `with_points` and the text results of the series `with_texts`
    pub(super) fn put_together(
        &self,
        with_points: &[i64],
        with_texts: &[i64],
    ) -> (Vec<Value>, Vec<Value>) {
        let points = with_points
            .iter()
            .filter_map(|id| self.here.get(id))
            .flat_map(|h| h.1.iter().cloned());
        let texts = with_texts
            .iter()
            .filter_map(|id| self.here.get(id))
            .flat_map(|h| h.2.iter().cloned());
        (points.collect(), texts.collect())
    }
}

/// Whether a result sent is at the time and of the value of one of a set here
struct Finder {
    said: HashSet<String>,
    texts: HashSet<Reading>,
    numbers: HashSet<Reading>,
}

impl Finder {
    fn of(points: &[Value], texts: &[Value]) -> Finder {
        let said = points.iter().map(point_id);
        Finder {
            said: said.chain(texts.iter().map(text_id)).collect(),
            texts: texts.iter().flat_map(text_read).collect(),
            numbers: points.iter().flat_map(point_read).collect(),
        }
    }

    fn has(&self, x: &Value, text: bool) -> bool {
        match text {
            true => {
                self.said.contains(&text_id(x))
                    || text_read(x).iter().any(|r| self.numbers.contains(r))
            }
            false => {
                self.said.contains(&point_id(x))
                    || point_read(x).iter().any(|r| self.texts.contains(r))
            }
        }
    }
}

/// The upload's result rows by what they say, each list of rows held once
#[derive(Default)]
struct ByValue {
    rows: Vec<Vec<Row>>,
    at: HashMap<(Option<String>, String, String, Amount), usize>,
}

/// What a row's result was measured in, as series are told apart
fn specimen_of(
    store: &Store<'_>,
    event_key: Option<&Value>,
    d: &Value,
    (r, row): (usize, &[Value]),
    records_of: &HashMap<&str, String>,
) -> String {
    if let Some(Value::Array(_)) = get(d, "keys") {
        let own = row_record(event_key, d, r).1;
        return own
            .and_then(|own| records_of.get(own.as_str()).cloned())
            .unwrap_or_default();
    }
    let text = |key: &str| match get(d, key) {
        Some(Value::Str(s)) => s.as_str(),
        _ => "",
    };
    let said = match get(d, "specimen") {
        Some(Value::Str(s)) => Some(s.as_str()),
        _ => None,
    };
    let panels = [text("order"), text("name")];
    let test = pstr_or(row.first());
    store.ctx.shelf.labs.specimen_said(&test, &panels, said)
}

impl ByValue {
    /// The rows of the upload's result events, by day or any, test, specimen and value
    fn of(store: &Store<'_>, src: &Value, series: &[&Map]) -> ByValue {
        let mut records_of: HashMap<&str, String> = HashMap::new();
        for s in series {
            let specimen = listed(store, s).1;
            for k in list(s.get(SPECIMEN_RECORDS)) {
                if let Value::Str(k) = k {
                    records_of.insert(k, specimen.clone());
                }
            }
        }
        let details = get(src, "details");
        let mut by: IndexMap<(Option<String>, String, String, Amount), Vec<Row>> = IndexMap::new();
        for e in maps(get(src, "events")) {
            let id = pstr(e.get("id"));
            let Some(d) = details.and_then(|d| get(d, &id)) else {
                continue;
            };
            for (r, row) in result_rows(d) {
                let (test, value) = row_says(store.ctx, row);
                let specimen = specimen_of(store, e.get("key"), d, (r, row), &records_of);
                for on in [Some(day(&pstr_or(e.get("t")))), None] {
                    let at = (on, test.clone(), specimen.clone(), value.clone());
                    by.entry(at).or_default().push((id.clone(), r));
                }
            }
        }
        // lists alike are one
        let mut out = ByValue::default();
        let mut held: HashMap<Vec<Row>, usize> = HashMap::new();
        for (at, rows) in by {
            let n = *held.entry(rows).or_insert_with_key(|rows| {
                out.rows.push(rows.clone());
                out.rows.len() - 1
            });
            out.at.insert(at, n);
        }
        out
    }

    fn list(&self, n: Option<usize>) -> &[Row] {
        n.and_then(|n| self.rows.get(n)).map_or(&[], Vec::as_slice)
    }

    /// The rows that may show result `x` of a listed lab: of its specimen, else those saying none; of its day, else of
    /// any
    fn like(&self, lab: &str, specimen: &str, x: &Value) -> Option<usize> {
        let all = items(x);
        let amount = match all.len() > 2 {
            true => measure(all),
            false => measure(&shown_only(all.get(1).cloned().unwrap_or(Value::Null))),
        };
        let shown = Held::list(all).reported();
        let shown = Some(strip(&shown).to_owned()).filter(|s| !s.is_empty());
        let says: Vec<Amount> = amount.into_iter().chain(shown.map(Amount::Text)).collect();
        let on = day(&pstr_or(all.first()));
        for on in [Some(on), None] {
            for of in [specimen, ""] {
                for value in &says {
                    let at = (on.clone(), lab.to_owned(), of.to_owned(), value.clone());
                    if let Some(&found) = self.at.get(&at) {
                        return Some(found);
                    }
                }
            }
        }
        None
    }
}

/// The rows of a result event's details that say a value
pub(super) fn result_rows(d: &Value) -> impl Iterator<Item = (usize, &[Value])> {
    let result = matches!(get(d, "type"), Some(Value::Str(t)) if t == "result");
    let rows = if result { list(get(d, "rows")) } else { &[] };
    rows.iter()
        .enumerate()
        .map(|(r, row)| (r, items(row)))
        .filter(|(_, row)| row.len() > 1)
}

/// Row `r` of a result event as the record it is: the event's key, and the row's own record's
pub(super) fn row_record(
    event_key: Option<&Value>,
    detail: &Value,
    r: usize,
) -> (Option<String>, Option<String>) {
    let text = |v: Option<&Value>| match v {
        Some(Value::Str(s)) => Some(s.clone()),
        _ => None,
    };
    let own = text(list(get(detail, "keys")).get(r)).filter(|k| record_key(k));
    (text(event_key), own)
}

/// A FHIR record's key without its server
fn id_alone(own: &str) -> String {
    let resource = |tail: &str| {
        tail.split_once('/').is_some_and(|(kind, id)| {
            !kind.is_empty()
                && kind.bytes().all(|b| b.is_ascii_alphabetic())
                && !id.is_empty()
                && !id.contains(['/', '?'])
        })
    };
    match own.strip_prefix("fhir:").and_then(|r| r.rsplit_once('|')) {
        Some((server, tail)) if !server.contains('\n') && resource(tail) => format!("fhir:{tail}"),
        _ => own.to_owned(),
    }
}

/// A row's test and value
type Says = (String, Amount);

/// The records the rows of events here are: those with their own record, and of the others how many of each
#[derive(Default)]
struct Here {
    records: HashSet<(String, Says)>,
    unnamed: HashMap<(Option<String>, Says), usize>,
}

impl Here {
    fn read(&mut self, store: &Store<'_>, found: Vec<Stored<'_>>) {
        for e in found {
            let mut of_event: HashMap<(Option<String>, Says), usize> = HashMap::new();
            for (r, row) in result_rows(e.detail()) {
                let (key, own) = row_record(get(e.body(), "key"), e.detail(), r);
                let says = row_says(store.ctx, row);
                match own {
                    Some(own) => {
                        self.records.insert((id_alone(&own), says));
                    }
                    None => *of_event.entry((key, says)).or_default() += 1,
                }
            }
            // the most one event has
            for (k, n) in of_event {
                let held = self.unnamed.entry(k).or_default();
                *held = (*held).max(n);
            }
        }
    }
}

/// Which of these rows of the upload are rows here saying the same: all, and those found by their own record
fn rows_here(
    store: &Store<'_>,
    src: &Value,
    asked: &BTreeSet<Row>,
    imports: &BTreeSet<i64>,
) -> (HashSet<Row>, HashSet<Row>) {
    let events: HashMap<String, &Map> = maps(get(src, "events"))
        .filter(|e| e.get("id").is_some())
        .map(|e| (pstr(e.get("id")), e))
        .collect();
    let details = get(src, "details");
    let mut sent: BTreeMap<&Row, (Option<String>, Option<String>, Says)> = BTreeMap::new();
    for row in asked {
        let (Some(e), Some(d)) = (events.get(&row.0), details.and_then(|d| get(d, &row.0))) else {
            continue;
        };
        let (key, own) = row_record(e.get("key"), d, row.1);
        let cells = list(get(d, "rows")).get(row.1).map_or(&[][..], items);
        let says = row_says(store.ctx, cells);
        sent.insert(row, (key, own.map(|o| id_alone(&o)), says));
    }
    let mut here = Here::default();
    let keys = sent.values().filter_map(|(key, ..)| key.as_deref());
    let found = store.with_keys(keys.filter(|k| !strip(k).is_empty()));
    here.read(store, found);
    let missing = sent.values().any(|(key, own, says)| {
        own.as_ref().is_some_and(|own| {
            !here.records.contains(&(own.clone(), says.clone()))
                && !here.unnamed.contains_key(&(key.clone(), says.clone()))
        })
    });
    if missing {
        here.read(store, store.lab_items(imports));
    }
    let by_record: HashSet<Row> = sent
        .iter()
        .filter(|(_, (_, own, says))| {
            own.as_ref()
                .is_some_and(|own| here.records.contains(&(own.clone(), says.clone())))
        })
        .map(|(row, _)| (*row).clone())
        .collect();
    let mut out = by_record.clone();
    for (row, (key, _, says)) in sent {
        if !out.contains(row)
            && let Some(n) = here.unnamed.get_mut(&(key, says))
            && *n > 0
        {
            *n -= 1;
            out.insert(row.clone());
        }
    }
    (out, by_record)
}

/// The upload's results that are another's, each with its row, and the rows of the rest that are records here
type Anothers = (BTreeMap<At, Option<Row>>, Vec<Row>);

/// The results sent that the series told apart have at their time and value: those only another series has, and the
/// blood test's own
fn alike_here(
    labs: &[Value],
    apart: &Apart,
    looks: &mut Looks,
) -> Result<(Vec<At>, Vec<At>), LogicError> {
    let (mut asked, mut sure) = (Vec::new(), Vec::new());
    let mut finders: HashMap<(Ids, Ids), Rc<Finder>> = HashMap::new();
    let mut finder = |points: &Ids, texts: &Ids, looks: &mut Looks| {
        let key = (points.clone(), texts.clone());
        if let Some(found) = finders.get(&key) {
            return Ok::<_, LogicError>(found.clone());
        }
        looks.spend(points.len() + texts.len())?;
        let (points, texts) = apart.put_together(points, texts);
        looks.spend(points.len() + texts.len())?;
        let found = Rc::new(Finder::of(&points, &texts));
        finders.insert(key, found.clone());
        Ok(found)
    };
    for (&i, m) in &apart.moved {
        let Some(s) = labs.get(i) else { continue };
        let in_own = finder(&m.own, &m.own, looks)?;
        let in_others = finder(&m.unit, &m.all, looks)?;
        for (text, field) in [(0u8, "pts"), (1, "txt")] {
            for (n, x) in list(get(s, field)).iter().enumerate() {
                if items(x).len() < 2 {
                    continue;
                }
                if in_own.has(x, text == 1) {
                    if m.specimen.is_empty() {
                        sure.push((i, text, n));
                    }
                } else if in_others.has(x, text == 1) {
                    asked.push((i, text, n));
                }
            }
        }
    }
    Ok((asked, sure))
}

/// The results asked about, as they are said, and the rows each may be
struct Alike<'a> {
    labs: &'a [Value],
    apart: &'a Apart,
    rows: ByValue,
    of: HashMap<At, Option<usize>>,
}

impl Alike<'_> {
    fn result(&self, x: &At) -> &Value {
        let field = if x.1 == 1 { "txt" } else { "pts" };
        let s = self.labs.get(x.0);
        s.and_then(|s| list(get(s, field)).get(x.2))
            .unwrap_or(&Value::Null)
    }

    fn said(&self, x: &At) -> (String, String) {
        let lab = self.apart.moved.get(&x.0).map_or("", |m| m.lab.as_str());
        let id = match x.1 == 1 {
            true => text_id(self.result(x)),
            false => point_id(self.result(x)),
        };
        (lab.to_owned(), id)
    }

    fn specimen(&self, x: &At) -> bool {
        let moved = self.apart.moved.get(&x.0);
        moved.is_some_and(|m| !m.specimen.is_empty())
    }

    fn list_of(&self, x: &At) -> Option<usize> {
        self.of.get(x).copied().flatten()
    }
}

/// Of the results another series has, those no row here speaks for; and of the blood test's own, those its series has
/// only as the other specimen's
fn new_ones(
    alike: &Alike<'_>,
    asked: &[At],
    sure: &[At],
    kept_in: &HashMap<usize, usize>,
    looks: &mut Looks,
) -> Result<BTreeSet<At>, LogicError> {
    let held = |list: Option<usize>| list.and_then(|n| kept_in.get(&n).copied()).unwrap_or(0);
    let mut by_list: IndexMap<Option<usize>, Vec<At>> = IndexMap::new();
    let mut taken: HashMap<Option<usize>, usize> = HashMap::new();
    for x in sure {
        *taken.entry(alike.list_of(x)).or_default() += 1;
    }
    for x in asked {
        by_list.entry(alike.list_of(x)).or_default().push(*x);
    }
    // as many are here as of the rows; where those are fewer and nothing tells whose they are, none is
    let mut new: BTreeSet<At> = BTreeSet::new();
    for (list, xs) in &by_list {
        let room = held(*list).saturating_sub(taken.get(list).copied().unwrap_or(0));
        if room < xs.len() {
            let one = xs.iter().map(|x| x.0).collect::<HashSet<_>>().len() == 1;
            new.extend(xs.iter().skip(if one { room } else { 0 }).copied());
        }
    }
    let mut urine: HashMap<(String, String), usize> = HashMap::new();
    for x in asked
        .iter()
        .filter(|x| alike.specimen(x) && !new.contains(x))
    {
        *urine.entry(alike.said(x)).or_default() += 1;
    }
    // how many of each result a series' own series here have
    let mut own: HashMap<Ids, HashMap<String, usize>> = HashMap::new();
    for x in sure {
        let said = alike.said(x);
        let found = urine.get(&said).copied().unwrap_or(0);
        if found == 0 || held(alike.list_of(x)) > 0 {
            continue;
        }
        let Some(mine) = alike.apart.moved.get(&x.0).map(|m| &m.own) else {
            continue;
        };
        if let Entry::Vacant(free) = own.entry(mine.clone()) {
            let (points, texts) = alike.apart.put_together(mine, mine);
            looks.spend(points.len() + texts.len())?;
            let mut counts: HashMap<String, usize> = HashMap::new();
            for id in points.iter().map(point_id).chain(texts.iter().map(text_id)) {
                *counts.entry(id).or_default() += 1;
            }
            free.insert(counts);
        }
        let here = own.get(mine).and_then(|c| c.get(&said.1));
        if here.copied().unwrap_or(0) <= found {
            new.insert(*x);
        }
    }
    Ok(new)
}

/// The upload's results that a series here has at their time and value, but that are another specimen's: each with its
/// row in the upload; and the rows of the others that are records of their own here
pub(super) fn anothers(
    store: &Store<'_>,
    src: &Value,
    labs: &[Value],
    apart: &Apart,
    looks: &mut Looks,
) -> Result<Anothers, LogicError> {
    let (asked, mut sure) = alike_here(labs, apart, looks)?;
    if asked.is_empty() {
        return Ok((BTreeMap::new(), Vec::new()));
    }
    let mut alike = Alike {
        labs,
        apart,
        rows: ByValue::default(),
        of: HashMap::new(),
    };
    let urine: HashSet<(String, String)> = asked
        .iter()
        .filter(|x| alike.specimen(x))
        .map(|x| alike.said(x))
        .collect();
    sure.retain(|x| urine.contains(&alike.said(x)));
    let series: Vec<&Map> = apart
        .moved
        .keys()
        .filter_map(|&i| labs.get(i).and_then(object_of))
        .collect();
    alike.rows = ByValue::of(store, src, &series);
    let of = asked
        .iter()
        .chain(&sure)
        .map(|x| {
            let found = apart
                .moved
                .get(&x.0)
                .and_then(|m| alike.rows.like(&m.lab, &m.specimen, alike.result(x)));
            (*x, found)
        })
        .collect();
    alike.of = of;
    let lists: BTreeSet<usize> = alike.of.values().flatten().copied().collect();
    let all_rows: BTreeSet<Row> = lists
        .iter()
        .flat_map(|&n| alike.rows.list(Some(n)).iter().cloned())
        .collect();
    let imports: BTreeSet<i64> = apart
        .each()
        .flat_map(|m| m.own.iter().chain(m.all.iter()))
        .filter_map(|id| apart.here.get(id).map(|h| h.0))
        .collect();
    let (kept, by_record) = rows_here(store, src, &all_rows, &imports);
    let kept_in: HashMap<usize, usize> = lists
        .iter()
        .map(|&n| {
            // each row once, where two events have one id
            let rows: BTreeSet<&Row> = alike.rows.list(Some(n)).iter().collect();
            (n, rows.into_iter().filter(|r| kept.contains(r)).count())
        })
        .collect();
    let new = new_ones(&alike, &asked, &sure, &kept_in, looks)?;
    let mut placed: BTreeMap<At, Option<Row>> = BTreeMap::new();
    let mut given: HashSet<Row> = kept;
    // how far each list of rows has been looked through
    let mut looked: HashMap<usize, usize> = HashMap::new();
    for x in &new {
        let n = alike.list_of(x);
        let mut row = None;
        if let Some(n) = n {
            let from = looked.entry(n).or_default();
            while let Some(r) = alike.rows.list(Some(n)).get(*from) {
                *from += 1;
                if !given.contains(r) {
                    row = Some(r.clone());
                    break;
                }
            }
        }
        given.extend(row.clone());
        placed.insert(*x, row);
    }
    let left: IndexSet<usize> = asked
        .iter()
        .filter(|x| !placed.contains_key(x))
        .filter_map(|x| alike.list_of(x))
        .collect();
    let records = left
        .iter()
        .flat_map(|&n| alike.rows.list(Some(n)))
        .filter(|r| by_record.contains(r))
        .cloned()
        .collect();
    Ok((placed, records))
}
