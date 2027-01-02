//! The corrections a person made applied to their records (`server/edits.py`), and listed with what each changed. A
//! correction finds its event by the event's key, and of those that share one, by what the event holds.

mod results;
pub mod shift;

use std::borrow::Cow;
use std::collections::hash_map::Entry;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::IndexSet;

use pycompat::json::{Int, Value, py_str};
use pycompat::text::{casefold, strip};
use pycompat::zone::Zone;

use self::results::apply_result_days;
use self::shift::{at_micros, clock_micros, parse, span};
use crate::Edition;
use crate::base::identity::{key_of, keys_of, marked_keys};
use crate::base::links::document_of;
use crate::base::names::{FOLDED, ROWS_FROM, folded_owned, said_pair};
use crate::calc::units::{text_of, truthy};
use crate::error::{Limit, LogicError};
use crate::fixes::draws::{self, Answers, Draws, Fix, Placed};
use crate::keys::marks::rows_held_in;
use crate::labs::points::{linked, not_same};
use crate::labs::shown::days_counted;
use crate::snapshot::ctx::{Ctx, Settings};
use crate::snapshot::records::{Event, Map, Records, Working};
use crate::snapshot::rows::{EditRow, Rows};

/// A rule for new imports
const RULE: &str = "kind_rule";
const LAB_KINDS: [&str; 2] = ["lab", "labitem"];
/// The kinds an entry can move between
pub const MOVABLE: [&str; 10] = [
    "visit",
    "contact",
    "procedure",
    "imaging",
    "study",
    "message",
    "appt_msg",
    "auto_msg",
    "letter",
    "document",
];
/// The corrections that can change which medications there are: no other is of a medication's record
pub const OF_MEDS: [&str; 4] = ["rename", "date", "hide", "merge"];
const CONTACT: &str = "contact";
const VISIT_NOTE: &str = "Recorded by the portal as an encounter in the chart; it wasn't a visit.";
const STAY_NOTE: &str = "Recorded as a hospital stay; marked in Sanguity as not one.";
/// Of a correction's value, what its entry says apart or not at all
const KEPT: [&str; 5] = ["was", "by", "tz", "only", "first"];

/// The most work corrections are let be, in glances: a correction's look at one event that has its key, or at one name
/// of those an event holds. In a release build one takes 20 to 30 ns, so that this many take about a second
pub const WORK_MOST: u64 = 40_000_000;
/// The most that corrections are let copy, in bytes: 32 for each value, and the bytes of each text
pub const COPIED_MOST: u64 = 128 << 20;

/// What `n` looks of any other kind count as, in glances: an event listed, a row, a listed id or a result compared or
/// copied. Each is ten, so that 4,000,000 of them are the most: some take longer than ten glances, up to 2 µs
pub const fn in_glances(n: u64) -> u64 {
    n.saturating_mul(10)
}

/// What applying the corrections leaves besides the records, for the rules that come after
#[derive(Default)]
pub struct Applied {
    /// The keys a mark finds each event hidden by hand by: a link to one says it is hidden, not gone
    pub hidden_keys: BTreeSet<String>,
    /// The lab events hidden by hand and their details: their results are on no lab day
    pub unlisted: Option<Records>,
    /// The records holding a file as imported, with the file's address, where one of them is hidden or merged away
    pub files: Vec<(Event, String)>,
}

/// The work done, against [`WORK_MOST`], and the bytes copied, against [`COPIED_MOST`]
#[derive(Default)]
pub(super) struct Work {
    glances: u64,
    copied: u64,
    /// Of the copies, those held only until the next merge
    cached: u64,
}

impl Work {
    /// `n` looks that aren't glances
    pub(super) fn spend(&mut self, n: usize) -> Result<(), LogicError> {
        self.glance(in_glances(n as u64))
    }

    fn glance(&mut self, n: u64) -> Result<(), LogicError> {
        self.glances = self.glances.saturating_add(n);
        if self.glances > WORK_MOST {
            return Err(LogicError::TooMuch(Limit::Corrections));
        }
        Ok(())
    }

    fn room(&self) -> Result<(), LogicError> {
        if self.copied.saturating_add(self.cached) > COPIED_MOST {
            return Err(LogicError::TooMuch(Limit::Corrections));
        }
        Ok(())
    }

    /// `bytes` of a text or more are about to be read or compared, which counts as work: 64 of them one look
    pub(super) fn read(&mut self, bytes: usize) -> Result<(), LogicError> {
        self.spend(bytes / 64)
    }

    /// `bytes` are about to be copied and kept
    pub(super) fn copy(&mut self, bytes: usize) -> Result<(), LogicError> {
        self.copied = self.copied.saturating_add(bytes as u64);
        self.room()
    }

    /// `bytes` are about to be copied into what a merge forgets
    fn cache(&mut self, bytes: usize) -> Result<(), LogicError> {
        self.cached = self.cached.saturating_add(bytes as u64);
        self.room()
    }

    fn forget(&mut self) {
        self.cached = 0;
    }
}

/// What each value is counted as beside its texts, whatever a pointer's width
const A_VALUE: usize = 32;

/// The bytes a copy of a value is counted as
pub(super) fn weight(value: &Value) -> usize {
    measure(value, A_VALUE)
}

/// The bytes of a value's texts alone, which is what reading it through takes
pub(super) fn texts(value: &Value) -> usize {
    measure(value, 0)
}

fn measure(value: &Value, each: usize) -> usize {
    let mut open = vec![value];
    let mut sum: usize = 0;
    while let Some(value) = open.pop() {
        let own = match value {
            Value::Str(s) => s.len(),
            Value::Decimal(_, s) | Value::Int(Int::Big(s)) => s.len(),
            Value::Array(items) => {
                open.extend(items);
                0
            }
            Value::Object(map) => {
                let mut keys: usize = 0;
                for (key, item) in map.iter() {
                    keys = keys.saturating_add(key.as_str().len());
                    open.push(item);
                }
                keys
            }
            _ => 0,
        };
        sum = sum.saturating_add(own).saturating_add(each);
    }
    sum
}

/// The bytes a copy of what is at `key` is counted as
pub(super) fn weight_at(event: &Event, key: &str) -> usize {
    match event.get(key) {
        Some(value) => weight(&value),
        None => A_VALUE,
    }
}

/// The bytes a copy of an event is counted as
pub(super) fn weight_of(event: &Event) -> usize {
    let typed = ["k", "t", "title"].map(|key| weight_at(event, key));
    let rest = event.rest.iter();
    let rest = rest.map(|(key, value)| key.as_str().len().saturating_add(weight(value)));
    typed.into_iter().chain(rest).fold(0, usize::saturating_add)
}

/// What is at `key`, taken out where it isn't read there again and copied where it is; a key taken keeps its place
fn take(
    map: &mut Map,
    key: &str,
    kept: bool,
    work: &mut Work,
) -> Result<Option<Value>, LogicError> {
    if !kept {
        return Ok(map
            .get_mut(key)
            .map(|held| std::mem::replace(held, Value::Null)));
    }
    let Some(value) = map.get(key) else {
        return Ok(None);
    };
    work.copy(weight(value))?;
    Ok(Some(value.clone()))
}

/// A list taken as `take` does, empty for anything else
fn take_list(
    map: &mut Map,
    key: &str,
    kept: bool,
    work: &mut Work,
) -> Result<Vec<Value>, LogicError> {
    Ok(match take(map, key, kept, work)? {
        Some(Value::Array(items)) => items,
        _ => Vec::new(),
    })
}

// ---------------------------------------------------------------- values

pub(super) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

pub(super) fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// What the value at `key` is, null where there is none
fn at(event: &Event, key: &str) -> Value {
    event.get(key).map_or(Value::Null, |v| v.into_owned())
}

fn said(event: &Event, key: &str) -> bool {
    truthy(event.get(key).as_deref())
}

/// Give an event a value, in its typed field where it has one that holds it
pub(super) fn set(event: &mut Event, key: &'static str, value: Value) {
    let held = match (key, value) {
        ("t", Value::Str(s)) => {
            event.t = Some(s.into());
            Value::Null
        }
        ("title", Value::Str(s)) => {
            event.title = Some(s.into());
            Value::Null
        }
        ("k", Value::Str(s)) if !s.is_empty() => {
            event.kind = s.into();
            Value::Null
        }
        (key, value) => {
            match key {
                "t" => event.t = None,
                "title" => event.title = None,
                "k" => event.kind = Default::default(),
                _ => {}
            }
            value
        }
    };
    event.rest.insert(key, held);
}

/// What makes two values equal to Python, their texts borrowed: 1 and 1.0 and True are one
#[derive(PartialEq, Eq, Hash)]
pub(super) enum Like<'a> {
    Number(String),
    Text(&'a str),
    Other(String),
}

pub(super) fn like(value: &Value) -> Like<'_> {
    match value {
        Value::Bool(b) => Like::Number(u8::from(*b).to_string()),
        Value::Int(_) => Like::Number(py_str(value)),
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 => {
            Like::Number(format!("{x:.0}"))
        }
        Value::Float(x) | Value::Decimal(x, _) => Like::Number(x.to_string()),
        Value::Str(s) => Like::Text(s),
        other => Like::Other(py_str(other)),
    }
}

/// [`like`] as one owned text
pub(super) fn same_key(value: &Value) -> String {
    match like(value) {
        Like::Number(n) => format!("n{n}"),
        Like::Text(s) => format!("s{s}"),
        Like::Other(other) => format!("j{other}"),
    }
}

/// The event's id a value names
pub(super) fn id_of(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        // neither names one, and is not read to find that out
        Value::Str(_) | Value::Array(_) | Value::Object(_) => None,
        _ => match like(value) {
            Like::Number(n) => n.parse().ok(),
            _ => None,
        },
    }
}

/// The list at `key` of an object, empty for anything else
fn list<'a>(value: Option<&'a Value>, key: &str) -> &'a [Value] {
    match value {
        Some(Value::Object(map)) => match map.get(key) {
            Some(Value::Array(items)) => items,
            _ => &[],
        },
        _ => &[],
    }
}

pub(super) fn object(value: Option<&Value>) -> Map {
    match value {
        Some(Value::Object(map)) => map.clone(),
        _ => Map::new(),
    }
}

fn detail_of(details: &Map, id: i64) -> Option<&Value> {
    details.get(&id.to_string())
}

// ---------------------------------------------------------------- what an event holds

/// Where the rows of a merged-in lab event are now: the event that took them, and which of its rows
#[derive(Clone, Copy)]
struct Taken {
    by: i64,
    start: usize,
    len: usize,
}

/// Each lab event whose rows another took
type Gave = HashMap<i64, Taken>;

/// The event that has a merged-in one's rows now, and where they are in it; the way there is shortened
fn where_now(gave: &mut Gave, id: i64, work: &mut Work) -> Result<Option<Taken>, LogicError> {
    let Some(&first) = gave.get(&id) else {
        return Ok(None);
    };
    let mut at = first;
    // a merged-in event takes no more rows, so no way comes round
    for _ in 0..gave.len() {
        let Some(&next) = gave.get(&at.by) else {
            break;
        };
        work.spend(1)?;
        at.by = next.by;
        at.start = at.start.saturating_add(next.start);
    }
    gave.insert(id, at);
    Ok(Some(at))
}

/// The slice of a list a merged-in event's rows are at
fn part<'a>(details: &'a Map, at: Taken, key: &str) -> &'a [Value] {
    let all = list(detail_of(details, at.by), key);
    let end = all.len().min(at.start.saturating_add(at.len));
    all.get(at.start.min(end)..end).unwrap_or_default()
}

/// Add what these rows hold, each counted before it is copied
fn hold(
    rows: &[Value],
    keys: &[Value],
    held: &mut BTreeSet<String>,
    work: &mut Work,
) -> Result<(), LogicError> {
    let name = |row: &Value| match row {
        Value::Array(cells) => cells.first().map_or(0, weight),
        _ => 0,
    };
    let read = |row: &Value| match row {
        Value::Array(cells) => cells.first().map_or(0, texts),
        _ => 0,
    };
    let bytes = rows
        .iter()
        .map(name)
        .chain(keys.iter().take(rows.len()).map(weight));
    work.cache(bytes.fold(0, usize::saturating_add))?;
    let bytes = rows
        .iter()
        .map(read)
        .chain(keys.iter().take(rows.len()).map(texts));
    work.read(bytes.fold(0, usize::saturating_add))?;
    work.spend(rows.len() / 16)?;
    rows_held_in(rows, keys, held);
    Ok(())
}

/// What an event holds, by which an edit finds this one of those sharing its key: a lab event's rows, a lab day's
/// those of the lab events it lists
fn holds(
    event: &Event,
    details: &Map,
    gave: &mut Gave,
    work: &mut Work,
) -> Result<BTreeSet<String>, LogicError> {
    let mut held = BTreeSet::new();
    let detail = detail_of(details, event.id);
    match &*event.kind {
        "labitem" => hold(list(detail, "rows"), list(detail, "keys"), &mut held, work)?,
        "lab" => {
            for id in list(detail, "ids") {
                let Value::Int(Int::Small(n)) = id else {
                    continue;
                };
                work.spend(1)?;
                if let Some(at) = where_now(gave, *n, work)? {
                    let (rows, keys) = (part(details, at, "rows"), part(details, at, "keys"));
                    hold(rows, keys, &mut held, work)?;
                } else {
                    let listed = detail_of(details, *n);
                    hold(list(listed, "rows"), list(listed, "keys"), &mut held, work)?;
                }
            }
        }
        _ => {}
    }
    Ok(held)
}

/// What a correction kept of what its event held
fn held(value: &Map, field: &str) -> Option<BTreeSet<String>> {
    let Some(Value::Array(items)) = value.get(field) else {
        return None;
    };
    let texts = items.iter().filter_map(|item| match item {
        Value::Str(text) => Some(text.clone()),
        _ => None,
    });
    Some(texts.collect::<BTreeSet<_>>()).filter(|held| !held.is_empty())
}

/// The events by each key they answer to, by their places in the list
type Index = HashMap<String, Vec<usize>>;

/// What finds the events a correction is of
struct Finder {
    index: Index,
    /// What each event was found to hold, until a merge changes what some hold
    holds: HashMap<i64, BTreeSet<String>>,
    /// What each lab day and lab event held before dates were fixed, which is what finds it after
    held_as: HashMap<i64, BTreeSet<String>>,
    gave: Gave,
}

impl Finder {
    fn of(events: &[Event]) -> Finder {
        let mut index = Index::new();
        for (place, event) in events.iter().enumerate() {
            for key in keys_of(event) {
                index.entry(key).or_default().push(place);
            }
        }
        Finder {
            index,
            holds: HashMap::new(),
            held_as: HashMap::new(),
            gave: Gave::new(),
        }
    }

    /// The events with this key, not `gone`, and of those the ones holding some of `held`
    fn find(
        &mut self,
        key: &str,
        held: Option<&BTreeSet<String>>,
        gone: &dyn Fn(i64) -> bool,
        records: &Records,
        work: &mut Work,
    ) -> Result<Vec<usize>, LogicError> {
        let mut found = Vec::new();
        for &place in self.index.get(key).into_iter().flatten() {
            work.glance(1)?;
            let Some(event) = records.events.get(place) else {
                continue;
            };
            if gone(event.id) {
                continue;
            }
            if let Some(held) = held {
                let own = match self.held_as.get(&event.id) {
                    Some(had) => had,
                    None => match self.holds.entry(event.id) {
                        Entry::Occupied(had) => had.into_mut(),
                        Entry::Vacant(free) => {
                            free.insert(holds(event, &records.details, &mut self.gave, work)?)
                        }
                    },
                };
                let (few, many) = if held.len() <= own.len() {
                    (held, own)
                } else {
                    (own, held)
                };
                // one looked for among 30,000 takes nine times as long as among ten
                let each = 1 + u64::from(many.len().max(1).ilog2().pow(2) / 24);
                work.glance((few.len() as u64).saturating_mul(each))?;
                let bytes = few.iter().map(String::len);
                work.glance(bytes.fold(0, usize::saturating_add) as u64 / 64)?;
                if !few.iter().any(|x| many.contains(x)) {
                    continue;
                }
            }
            found.push(place);
        }
        Ok(found)
    }
}

// ---------------------------------------------------------------- the list of corrections

/// The bytes what an entry was is counted as
fn weight_of_was(event: &Event) -> usize {
    let fields = ["k", "t", "title"].map(|key| weight_at(event, key));
    fields.into_iter().fold(0, usize::saturating_add)
}

fn was(event: &Event) -> Value {
    let mut out = Map::new();
    for key in ["k", "t", "title"] {
        out.insert(key, at(event, key));
    }
    Value::Object(out)
}

/// Whose a correction is: the account's name, else the name its value keeps
fn by(row: &EditRow, value: &Map, users: &HashMap<i64, &str>) -> Value {
    match row.created_by.and_then(|id| users.get(&id)) {
        Some(name) if !name.is_empty() => text(name),
        _ => value.get("by").cloned().unwrap_or(Value::Null),
    }
}

/// One correction as the records list it
fn entry(
    row: &EditRow,
    value: &Map,
    ids: Vec<i64>,
    found: bool,
    was: Value,
    users: &HashMap<i64, &str>,
) -> Map {
    let shown: Map = value
        .iter()
        .filter(|(key, _)| !KEPT.contains(&key.as_str()))
        .map(|(key, item)| (key.as_str().to_owned(), item.clone()))
        .collect();
    let mut out = Map::new();
    out.insert("id", int(row.id));
    out.insert("action", text(&row.action));
    out.insert("found", Value::Bool(found));
    out.insert("ids", Value::Array(ids.into_iter().map(int).collect()));
    out.insert("value", Value::Object(shown));
    out.insert("was", was);
    out.insert("by", by(row, value, users));
    out.insert("at", int(row.at));
    out
}

/// A date's or a result day's correction as the records list it: what it was is what its value says alone
fn rd_entry(
    row: &EditRow,
    value: &Map,
    ids: Vec<i64>,
    found: bool,
    users: &HashMap<i64, &str>,
) -> Map {
    let before = value.get("was").cloned().unwrap_or(Value::Null);
    entry(row, value, ids, found, before, users)
}

// ---------------------------------------------------------------- dates of lab days and lab events

/// The zone a date was typed in: the one kept with it, else that of the person who typed it, else the server's
fn zone_of(row: &EditRow, value: &Map, rows: &Rows, ctx: &Ctx) -> Zone {
    if let Some(Value::Str(name)) = value.get("tz")
        && let Some(zone) = Zone::named(name)
    {
        return zone;
    }
    let settings = Settings::resolve(rows, None, row.created_by, ctx.edition);
    Zone::named(settings.text("dates.timeZone")).unwrap_or_else(|| ctx.zone.clone())
}

/// A date correction of a lab day or a lab event, with the events it found
struct Dated<'a> {
    row: &'a EditRow,
    value: Map,
    hits: Vec<i64>,
}

/// The dates of lab days and lab events, once placed
struct Dates<'a> {
    draws: Draws,
    dated: Vec<Dated<'a>>,
    applied: HashMap<i64, Vec<i64>>,
}

// ---------------------------------------------------------------- one correction

/// The event at a new start time, its end as far after it as before; an end that can't be worked out is left
fn move_event(event: &mut Event, t: &Value, work: &mut Work) -> Result<(), LogicError> {
    let was = match &event.t {
        Some(t) => Cow::Borrowed(&**t),
        None => Cow::Owned(py_str(event.rest.get("t").unwrap_or(&Value::Null))),
    };
    let end = event.rest.get("end");
    let bytes = was.len().saturating_add(texts(t));
    work.read(bytes.saturating_add(end.map_or(0, texts)))?;
    let start = parse(&was);
    let span = match (start, end.filter(|&end| truthy(Some(end)))) {
        (Some(start), Some(end)) => parse(&py_str(end)).map(|end| span(&start, &end)),
        _ => None,
    };
    let moved = match (span, parse(&py_str(t))) {
        (Some(span), Some(new)) => clock_micros(&new)
            .checked_add(span)
            .and_then(at_micros)
            .map(|at| Value::Str(at.without_micros().isoformat())),
        _ => None,
    };
    set(event, "t", t.clone());
    if let Some(moved) = moved {
        event.rest.insert("end", moved);
    }
    Ok(())
}

/// Whether events of these kinds can be one: lab days with lab days, lab events with lab events
fn mergeable(a: &str, b: &str) -> bool {
    a == b || !(LAB_KINDS.contains(&a) || LAB_KINDS.contains(&b))
}

/// Whether an event with details `a`, one with details `b` merged into it, would no longer show the file `b` holds
fn loses_file(
    rows: &Rows,
    a: Option<&Value>,
    b: Option<&Value>,
    work: &mut Work,
) -> Result<bool, LogicError> {
    fn field<'v>(d: Option<&'v Value>, key: &str) -> Option<&'v Value> {
        match d {
            Some(Value::Object(d)) => d.get(key),
            _ => None,
        }
    }
    let is_file =
        |kind: Option<&Value>| matches!(kind, Some(Value::Str(kind)) if kind.as_str() == "file");
    let Some(url) = field(b, "url").filter(|&url| truthy(Some(url))) else {
        return Ok(false);
    };
    if !is_file(field(b, "type")) {
        return Ok(false);
    }
    let kind = field(a, "type");
    if truthy(kind) && !is_file(kind) {
        return Ok(true);
    }
    let Some(mine) = field(a, "url").filter(|&mine| truthy(Some(mine))) else {
        return Ok(false);
    };
    work.read(texts(mine).saturating_add(texts(url)))?;
    if mine == url {
        return Ok(false);
    }
    let sha = |url: &Value| {
        let url = py_str(url);
        let name = document_of(&url)?;
        let row = rows.documents.iter().find(|row| &*row.id == name)?;
        row.sha.clone()
    };
    Ok(match sha(mine) {
        Some(first) if !first.is_empty() => sha(url) != Some(first),
        _ => true,
    })
}

/// `n` values of a list, and nulls for what it lacks
fn padded(mut items: Vec<Value>, n: usize) -> Vec<Value> {
    items.resize_with(n, || Value::Null);
    items
}

fn whole(event: &Event, key: &str) -> Option<i64> {
    match event.get(key).as_deref() {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

/// What is still read of a merged-in event, which is then copied rather than taken
#[derive(Clone, Copy)]
struct Read {
    /// Its details: it is listed with the lab events hidden
    details: bool,
    /// The event's own fields: it is one of those, or holds a file
    event: bool,
}

/// The rows of the second event after the first's, with their keys and where each came in
fn merge_rows(
    d: &mut Map,
    b: &mut Map,
    other: &Event,
    read: Read,
    work: &mut Work,
) -> Result<(usize, usize), LogicError> {
    let rows = take_list(b, "rows", read.details, work)?;
    let mut mine = match d.get_mut("rows") {
        Some(Value::Array(mine)) => std::mem::take(mine),
        _ => Vec::new(),
    };
    let (had, came) = (mine.len(), rows.len());
    // moving a row costs little beside looking at one
    work.spend(came / 16 + 1)?;
    let keyed = |map: &Map| matches!(map.get("keys"), Some(Value::Array(_)));
    if keyed(d) || keyed(b) {
        let mut keys = padded(take_list(d, "keys", false, work)?, had);
        keys.extend(padded(take_list(b, "keys", read.details, work)?, came));
        d.insert("keys", Value::Array(keys));
    }
    let mut from = padded(take_list(d, ROWS_FROM, false, work)?, had);
    let mut theirs = padded(take_list(b, ROWS_FROM, read.details, work)?, came);
    // a row that doesn't say where it came in came with its event
    let own = [at(other, "imp"), at(other, "t")];
    let bytes = weight(&own[0]).saturating_add(weight(&own[1]));
    for pair in &mut theirs {
        if !said_pair(pair) {
            work.copy(bytes)?;
            *pair = Value::Array(own.to_vec());
        }
    }
    from.append(&mut theirs);
    d.insert(ROWS_FROM, Value::Array(from));
    let mut rows = rows;
    if had > 0 {
        mine.append(&mut rows);
        rows = mine;
    }
    d.insert("rows", Value::Array(rows));
    Ok((had, came))
}

/// The second lab day's list after the first's, without what that one lists
fn merge_ids(d: &mut Map, b: &mut Map, read: Read, work: &mut Work) -> Result<(), LogicError> {
    if !matches!(b.get("ids"), Some(Value::Array(_))) {
        return Ok(());
    }
    let Some(Value::Array(mine)) = d.get_mut("ids") else {
        return Ok(());
    };
    let more = take_list(b, "ids", read.details, work)?;
    work.spend((mine.len() + more.len()) / 4 + 1)?;
    let bytes = mine.iter().chain(&more).map(texts);
    work.read(bytes.fold(0, usize::saturating_add))?;
    let had: HashSet<Like> = mine.iter().map(like).collect();
    let new: Vec<bool> = more.iter().map(|id| !had.contains(&like(id))).collect();
    drop(had);
    let new = more.into_iter().zip(new);
    mine.extend(new.filter_map(|(id, new)| new.then_some(id)));
    Ok(())
}

/// The second event into the first. Answers where the second's rows went in the first's, and how many.
fn merge(
    events: &mut [Event],
    details: &mut Map,
    (first, second): (usize, usize),
    edition: Edition,
    read: Read,
    work: &mut Work,
) -> Result<Option<(usize, usize)>, LogicError> {
    let Ok([into, other]) = events.get_disjoint_mut([first, second]) else {
        return Ok(None);
    };
    // two entries of one id have the same details
    let same = into.id == other.id;
    let read = Read {
        details: read.details || same,
        event: read.event || same,
    };
    let counted = [whole(into, "abn"), whole(other, "abn")];
    if said(other, "abn")
        && !said(into, "abn")
        && let Some(abn) = take(&mut other.rest, "abn", read.event, work)?
    {
        into.rest.insert("abn", abn);
    }
    if into.kind == other.kind
        && !LAB_KINDS.contains(&&*into.kind)
        && said(other, "sub")
        && !said(into, "sub")
    {
        let day = if said(other, "sub_t") { "sub_t" } else { "t" };
        let sub = take(&mut other.rest, "sub", read.event, work)?;
        into.rest.insert("sub", sub.unwrap_or(Value::Null));
        work.copy(weight_at(other, day))?;
        into.rest.insert("sub_t", at(other, day));
    }
    let (a, b) = (into.id.to_string(), other.id.to_string());
    let mut d = match details.get_mut(&a) {
        Some(Value::Object(d)) => std::mem::take(d),
        _ => Map::new(),
    };
    let mut theirs = match details.get_mut(&b) {
        Some(Value::Object(theirs)) if !same => Some(std::mem::take(theirs)),
        _ => None,
    };
    if same {
        let mut bytes: usize = 0;
        for (key, value) in d.iter() {
            bytes = bytes.saturating_add(key.as_str().len() + weight(value));
        }
        work.copy(bytes)?;
        theirs = Some(d.clone());
    }
    let mut moved = None;
    if let Some(mut b) = theirs {
        let has_rows = matches!(b.get("rows"), Some(Value::Array(rows)) if !rows.is_empty());
        let keys: Vec<String> = b.keys().map(|key| key.as_str().to_owned()).collect();
        for key in &keys {
            let empty = match d.get(key) {
                None | Some(Value::Null) => true,
                Some(Value::Str(s)) => s.is_empty(),
                Some(Value::Array(a)) => a.is_empty(),
                _ => false,
            };
            let rows = ["rows", "keys", ROWS_FROM].contains(&key.as_str());
            // two lists of a lab day are joined below
            let lists = |map: &Map| matches!(map.get("ids"), Some(Value::Array(_)));
            let ids = key == "ids" && lists(&d) && lists(&b);
            if empty
                && !(rows && has_rows)
                && !ids
                && let Some(value) = take(&mut b, key, read.details, work)?
            {
                d.insert(key.clone(), value);
            }
        }
        merge_ids(&mut d, &mut b, read, work)?;
        if has_rows {
            moved = Some(merge_rows(&mut d, &mut b, other, read, work)?);
            let mut merged = folded_owned(take(&mut into.rest, FOLDED, false, work)?, edition);
            work.copy(weight_at(other, "imp") + weight_at(other, "t"))?;
            merged.push(Value::Array(vec![at(other, "imp"), at(other, "t")]));
            let more = folded_owned(take(&mut other.rest, FOLDED, read.event, work)?, edition);
            work.spend(more.len() / 16 + 1)?;
            merged.extend(more);
            into.rest.insert(FOLDED, Value::Array(merged));
            if let [Some(a), Some(b)] = counted
                && let Some(both) = a.checked_add(b)
            {
                into.rest.insert("abn", int(both));
            }
        }
        if !same && let Some(Value::Object(left)) = details.get_mut(&other.id.to_string()) {
            *left = b;
        }
    }
    let mut merged = match d.get_mut("merged") {
        Some(Value::Array(merged)) => std::mem::take(merged),
        _ => Vec::new(),
    };
    work.copy(
        ["k", "t", "title", "imp"]
            .map(|key| weight_at(other, key))
            .into_iter()
            .fold(0, usize::saturating_add),
    )?;
    let mut gone = match was(other) {
        Value::Object(was) => was,
        _ => Map::new(),
    };
    gone.insert("imp", at(other, "imp"));
    merged.push(Value::Object(gone));
    work.spend(1)?;
    d.insert("merged", Value::Array(merged));
    details.insert(a, Value::Object(d));
    Ok(moved)
}

/// What the corrections have changed so far
#[derive(Default)]
struct Done {
    hidden: BTreeSet<i64>,
    /// A lab day merged in, to the ids it listed then: it is hidden with them where all are
    merged_days: HashMap<i64, Vec<Option<i64>>>,
    /// An event merged in, to the one it went into
    folded: BTreeMap<i64, i64>,
    /// An event hidden by its own correction, to that one's id and whether it hides only what was on it then
    hid_by: HashMap<i64, (i64, bool)>,
    /// Events moved to another category on their own, which a rule leaves alone
    kind_set: HashSet<i64>,
    /// The lab days whose lists change
    days: BTreeSet<String>,
    /// Whether any event's time changed
    moved: bool,
}

impl Done {
    fn gone(&self, id: i64) -> bool {
        self.hidden.contains(&id) || self.folded.contains_key(&id)
    }
}

fn to_kind(event: &mut Event, details: &mut Map, kind: &str) {
    set(event, "k", text(kind));
    let id = event.id.to_string();
    let noted = matches!(details.get(&id), Some(Value::Object(d))
        if d.get("note") == Some(&text(VISIT_NOTE)));
    if kind != CONTACT
        && noted
        && let Some(Value::Object(d)) = details.get_mut(&id)
    {
        d.remove("note");
    }
}

/// The kind a value names, where it is one an entry can move to
fn movable(value: Option<&Value>) -> Option<&str> {
    match value {
        Some(Value::Str(kind)) if MOVABLE.contains(&kind.as_str()) => Some(kind),
        _ => None,
    }
}

/// A correction's value; anything that is no object reads as one with nothing in it
fn dict(row: &EditRow) -> Map {
    object(row.value.as_ref())
}

/// A value that says something and is no object: nothing can be read from it
fn unreadable(row: &EditRow) -> bool {
    let value = row.value.as_ref();
    !matches!(value, Some(Value::Object(_))) && truthy(value)
}

struct Apply<'a> {
    rows: &'a Rows,
    ctx: &'a Ctx<'a>,
    users: HashMap<i64, &'a str>,
    /// Whether a merge says which event went into the first: where the corrections aren't just those saved
    given: bool,
    finder: Finder,
    done: Done,
    /// The lab events that will be hidden, and the entries holding a file: a merge leaves theirs where they are
    hidden: HashSet<i64>,
    filed: HashSet<i64>,
    listed: Vec<Map>,
    work: Work,
}

impl Apply<'_> {
    fn find(
        &mut self,
        key: &str,
        held: Option<&BTreeSet<String>>,
        records: &Records,
    ) -> Result<Vec<usize>, LogicError> {
        let done = &self.done;
        self.finder
            .find(key, held, &|id| done.gone(id), records, &mut self.work)
    }

    /// The dates of lab days and lab events, applied first, whatever is hidden or merged. `own`: the corrections of
    /// events, from which those that are dates of these are taken.
    fn dates<'r>(
        &mut self,
        own: &mut Vec<&'r EditRow>,
        records: &mut Records,
        before: Option<draws::Before>,
    ) -> Result<Option<Dates<'r>>, LogicError> {
        let mut dated = Vec::new();
        let dates = own.iter().filter(|row| &*row.action == "date");
        for &row in dates.filter(|row| !unreadable(row)) {
            let value = dict(row);
            let found = self.find(&row.target_key, held(&value, "holds").as_ref(), records)?;
            let events = found.iter().filter_map(|&at| records.events.get(at));
            let labs = events.filter(|e| LAB_KINDS.contains(&&*e.kind));
            let hits: Vec<i64> = labs.map(|e| e.id).collect();
            if !hits.is_empty() {
                dated.push(Dated { row, value, hits });
            }
        }
        if dated.is_empty() {
            return Ok(None);
        }
        let taken: HashSet<i64> = dated.iter().map(|d| d.row.id).collect();
        own.retain(|row| !taken.contains(&row.id));
        let labs = records.events.iter();
        for event in labs.filter(|e| LAB_KINDS.contains(&&*e.kind)) {
            let held = holds(
                event,
                &records.details,
                &mut self.finder.gave,
                &mut self.work,
            )?;
            self.work.spend(held.len())?;
            self.finder.held_as.insert(event.id, held);
        }
        let merges = self.joins(own, records)?;
        let mut fixes = Vec::with_capacity(dated.len());
        for one in &dated {
            let fix = Fix {
                id: one.row.id,
                to: py_str(one.value.get("t").unwrap_or(&Value::Null)),
                zone: zone_of(one.row, &one.value, self.rows, self.ctx),
            };
            fixes.push((fix, one.hits.clone()));
        }
        let mut draws = Draws::new(fixes, merges, records, before, self.ctx, &mut self.work)?;
        let Placed {
            made,
            changed,
            applied,
        } = draws.place(records, &mut self.work)?;
        records.events.extend(made);
        self.done.days.extend(changed);
        self.done.moved = true;
        self.finder.holds.clear();
        self.work.forget();
        Ok(Some(Dates {
            draws,
            dated,
            applied,
        }))
    }

    /// The lab days and lab events merged, as the merges will have them once what's hidden is left out
    fn joins(
        &mut self,
        own: &[&EditRow],
        records: &Records,
    ) -> Result<HashMap<i64, i64>, LogicError> {
        let mut joins: HashMap<i64, i64> = HashMap::new();
        let merges = own.iter().filter(|row| &*row.action == "merge");
        for row in merges.filter(|row| !unreadable(row)) {
            let value = dict(row);
            let gone = |id: i64| joins.contains_key(&id);
            let other = row.other_key.as_deref().unwrap_or_default();
            let (mine, theirs) = (held(&value, "holds"), held(&value, "other_holds"));
            let finder = &mut self.finder;
            let work = &mut self.work;
            let a = finder.find(&row.target_key, mine.as_ref(), &gone, records, work)?;
            let b = finder.find(other, theirs.as_ref(), &gone, records, work)?;
            let event = |found: &[usize]| found.first().and_then(|&at| records.events.get(at));
            if let (Some(a), Some(b)) = (event(&a), event(&b))
                && a.id != b.id
                && LAB_KINDS.contains(&&*a.kind)
                && mergeable(&a.kind, &b.kind)
            {
                joins.insert(b.id, a.id);
            }
        }
        Ok(joins)
    }

    fn one(&mut self, row: &EditRow, records: &mut Records) -> Result<(), LogicError> {
        let value = dict(row);
        if unreadable(row) && ["rename", "date", "kind", "merge"].contains(&&*row.action) {
            return self.list(row, &value, &[], false, records);
        }
        let hits = self.find(&row.target_key, held(&value, "holds").as_ref(), records)?;
        if &*row.action == "merge" {
            return self.merged(row, &value, &hits, records);
        }
        for &place in &hits {
            let Some(event) = records.events.get_mut(place) else {
                continue;
            };
            let id = event.id;
            match &*row.action {
                "hide" => {
                    let only = truthy(value.get("only"));
                    self.done.hid_by.insert(id, (row.id, only));
                    self.done.hidden.insert(id);
                }
                "rename" => {
                    if let Some(title) = value.get("title").filter(|t| truthy(Some(t))) {
                        self.work.copy(weight(title))?;
                        set(event, "title", title.clone());
                    }
                }
                "date" => {
                    if let Some(t) = value.get("t").filter(|t| truthy(Some(t))) {
                        self.work.copy(weight(t))?;
                        move_event(event, t, &mut self.work)?;
                        self.done.moved = true;
                    }
                }
                "kind" if MOVABLE.contains(&&*event.kind) => {
                    if let Some(kind) = movable(value.get("k")) {
                        to_kind(event, &mut records.details, kind);
                        self.done.kind_set.insert(id);
                    }
                }
                "not_stay" if &*event.kind == "stay" => {
                    set(event, "k", text("visit"));
                    event.rest.remove("end");
                    let mut d = object(detail_of(&records.details, id));
                    d.insert("type", text("visit"));
                    d.insert("note", text(STAY_NOTE));
                    records.details.insert(id.to_string(), Value::Object(d));
                    if let Some(title) = value.get("title").filter(|t| truthy(Some(t))) {
                        self.work.copy(weight(title))?;
                        set(event, "title", title.clone());
                    }
                }
                _ => {}
            }
        }
        self.list(row, &value, &hits, !hits.is_empty(), records)
    }

    /// The correction listed with the events at these places
    fn list(
        &mut self,
        row: &EditRow,
        value: &Map,
        places: &[usize],
        found: bool,
        records: &Records,
    ) -> Result<(), LogicError> {
        self.work.spend(places.len())?;
        let events: Vec<&Event> = places
            .iter()
            .filter_map(|&at| records.events.get(at))
            .collect();
        let before = match value.get("was").filter(|w| truthy(Some(w))) {
            Some(before) => before.clone(),
            None => match events.first() {
                Some(first) => {
                    self.work.copy(weight_of_was(first))?;
                    was(first)
                }
                None => Value::Null,
            },
        };
        let ids = events.iter().map(|e| e.id).collect();
        let listed = entry(row, value, ids, found, before, &self.users);
        self.listed.push(listed);
        Ok(())
    }

    fn merged(
        &mut self,
        row: &EditRow,
        value: &Map,
        hits: &[usize],
        records: &mut Records,
    ) -> Result<(), LogicError> {
        let other = row.other_key.as_deref().unwrap_or_default();
        let others = self.find(other, held(value, "other_holds").as_ref(), records)?;
        let both = match (hits.first(), others.first()) {
            (Some(&a), Some(&b)) if a != b => {
                let events = (records.events.get(a), records.events.get(b));
                match events {
                    (Some(x), Some(y)) if mergeable(&x.kind, &y.kind) => Some((a, b)),
                    _ => None,
                }
            }
            _ => None,
        };
        // of kinds that can't be one: not applied
        let Some((first, second)) = both else {
            let one = hits.get(..hits.len().min(1)).unwrap_or_default();
            return self.list(row, value, one, false, records);
        };
        let ids = |at: usize| records.events.get(at).map(|e| e.id);
        let (Some(a), Some(b)) = (ids(first), ids(second)) else {
            return Ok(());
        };
        let hides = loses_file(
            self.rows,
            detail_of(&records.details, a),
            detail_of(&records.details, b),
            &mut self.work,
        )?;
        let kind = records.events.get(second).map(|e| &*e.kind);
        let hidden = kind == Some("labitem") && self.hidden.contains(&b);
        // one whose lab events all will be hidden may go with them: whether it does is seen once the rules have moved
        // them, and the merge takes its list. Rules hide no more than that, so no other list is kept
        let listed = list(detail_of(&records.details, b), "ids");
        let may_go = kind == Some("lab")
            && a != b
            && !listed.is_empty()
            && listed
                .iter()
                .all(|id| id_of(id).is_some_and(|id| self.hidden.contains(&id)));
        if may_go {
            self.work.copy(listed.len().saturating_mul(A_VALUE))?;
            let listed = listed.iter().map(id_of).collect();
            self.done.merged_days.insert(b, listed);
        }
        let read = Read {
            details: hidden,
            event: hidden || self.filed.contains(&b),
        };
        let moved = merge(
            &mut records.events,
            &mut records.details,
            (first, second),
            self.ctx.edition,
            read,
            &mut self.work,
        )?;
        if let Some((start, len)) = moved
            && !hidden
            && a != b
        {
            self.finder.gave.insert(b, Taken { by: a, start, len });
        }
        self.finder.holds.clear();
        self.work.forget();
        self.done.days.insert(a.to_string());
        self.done.folded.insert(b, a);
        self.list(row, value, &[first], true, records)?;
        let other = match records.events.get(second) {
            Some(second) => {
                self.work.copy(weight_of_was(second))?;
                was(second)
            }
            None => Value::Null,
        };
        if let Some(listed) = self.listed.last_mut() {
            listed.insert("other", other);
            if hides {
                listed.insert("hides", Value::Bool(true));
            }
            if self.given || self.ctx.edition == Edition::Phone {
                listed.insert("other_id", int(b));
            }
        }
        Ok(())
    }

    /// The rules for new imports, after the entries' own corrections, so they match what the page shows
    fn rules(&mut self, rules: &[&EditRow], records: &mut Records) -> Result<(), LogicError> {
        if rules.is_empty() {
            return Ok(());
        }
        let imports = records.rest.get("imports");
        let sources: HashMap<&str, String> = match imports {
            Some(Value::Object(imports)) => imports
                .iter()
                .filter_map(|(id, import)| match import {
                    Value::Object(import) => {
                        let origin = text_of(import.get("origin"));
                        let format = text_of(import.get("format"));
                        Some((id.as_str(), format!("{origin}|{format}")))
                    }
                    _ => None,
                })
                .collect(),
            _ => HashMap::new(),
        };
        let mut alike: HashMap<(Option<&str>, String), Vec<usize>> = HashMap::new();
        for (place, event) in records.events.iter().enumerate() {
            if self.done.gone(event.id) || self.done.kind_set.contains(&event.id) {
                continue;
            }
            let source = sources
                .get(py_str(&at(event, "imp")).as_str())
                .map(String::as_str);
            self.work.read(source.map_or(0, str::len))?;
            let title = casefold(strip(&text_of(event.get("title").as_deref())));
            alike.entry((source, title)).or_default().push(place);
        }
        for row in rules {
            let value = dict(row);
            let title = casefold(strip(&text_of(value.get("title"))));
            let source = match value.get("source") {
                None | Some(Value::Null) => Some(None),
                Some(Value::Str(source)) => Some(Some(source.as_str())),
                _ => None,
            };
            let to = movable(value.get("k"));
            let from = like(value.get("from").unwrap_or(&Value::Null));
            let same = source.and_then(|source| alike.get(&(source, title)));
            let mut hits = Vec::new();
            for &place in same.into_iter().flatten() {
                self.work.spend(1)?;
                let Some(event) = records.events.get(place) else {
                    continue;
                };
                // the kind as it is held, compared where it is
                let held = event.rest.get("k").unwrap_or(&Value::Null);
                let bytes = match &*event.kind {
                    "" => texts(held),
                    kind => kind.len(),
                };
                self.work.read(bytes)?;
                let kind = match &*event.kind {
                    "" => like(held),
                    kind => Like::Text(kind),
                };
                if to.is_some() && kind == from {
                    hits.push(place);
                }
            }
            if let Some(to) = to {
                for &place in &hits {
                    if let Some(event) = records.events.get_mut(place) {
                        to_kind(event, &mut records.details, to);
                    }
                }
            }
            self.list(row, &value, &hits, !hits.is_empty(), records)?;
            if let Some(listed) = self.listed.last_mut() {
                let mut before = Map::new();
                before.insert("k", value.get("from").cloned().unwrap_or(Value::Null));
                before.insert("title", value.get("title").cloned().unwrap_or(Value::Null));
                listed.insert("was", Value::Object(before));
            }
        }
        Ok(())
    }
}

// ---------------------------------------------------------------- what is hidden or merged away

/// Each merged-in event to the one it ended up in, through merges of that one
fn ends(folded: &BTreeMap<i64, i64>) -> BTreeMap<i64, i64> {
    let mut into: BTreeMap<i64, i64> = BTreeMap::new();
    for &id in folded.keys() {
        let mut path = vec![id];
        let mut end = id;
        // a merged-in event is found by no later merge, so no chain comes round
        while let Some(&next) = folded.get(&end) {
            if let Some(&known) = into.get(&end) {
                end = known;
                break;
            }
            end = next;
            path.push(end);
        }
        for step in path {
            if step != end {
                into.insert(step, end);
            }
        }
    }
    into
}

/// A lab day hidden hides the lab events it lists, and one all of whose lab events are hidden goes with them
fn hide_lab_days(records: &Records, done: &mut Done, draws: Option<&Draws>) {
    let kinds: HashMap<i64, &str> = records.events.iter().map(|e| (e.id, &*e.kind)).collect();
    let ids = |event: &Event| {
        (&*event.kind == "lab").then(|| list(detail_of(&records.details, event.id), "ids"))
    };
    for event in &records.events {
        let Some(listed) = ids(event) else { continue };
        if !done.hidden.contains(&event.id) {
            continue;
        }
        let how = done.hid_by.get(&event.id).copied();
        let items = listed.iter().filter_map(id_of);
        let mut with: Vec<i64> = items
            .filter(|id| kinds.get(id) == Some(&"labitem"))
            .collect();
        if let (Some(draws), Some((hid, only))) = (draws, how) {
            with.extend(draws.hidden_with(event.id, hid, only));
        }
        for id in with {
            done.hidden.insert(id);
            if let Some(how) = how {
                done.hid_by.entry(id).or_insert(how);
            }
        }
    }
    for event in &records.events {
        let Some(listed) = ids(event) else { continue };
        let gone = |id: Option<i64>| id.is_some_and(|id| done.hidden.contains(&id));
        let all = match done.merged_days.get(&event.id) {
            Some(listed) => !listed.is_empty() && listed.iter().all(|&id| gone(id)),
            None => !listed.is_empty() && listed.iter().all(|id| gone(id_of(id))),
        };
        if all {
            done.hidden.insert(event.id);
        }
    }
}

/// The lab days' lists without what is gone, and then without the lab days left listing nothing. A lab event merged
/// into another is listed where that one is, each by one lab day.
fn relist(details: &mut Map, done: &mut Done, into: &BTreeMap<i64, i64>) -> BTreeSet<i64> {
    let mut changed = Vec::new();
    let gone = |id: &Value| id_of(id).is_some_and(|id| done.gone(id));
    let lists: Vec<(String, Vec<Value>, bool)> = details
        .iter()
        .filter_map(|(key, d)| {
            let Value::Object(d) = d else { return None };
            let Some(Value::Array(ids)) = d.get("ids") else {
                return None;
            };
            let day = d.get("type") == Some(&text("labday"));
            Some((key.as_str().to_owned(), ids.clone(), day))
        })
        .collect();
    let mut lister: HashMap<String, &str> = HashMap::new();
    for (key, ids, _) in &lists {
        for id in ids.iter().filter(|id| !gone(id)) {
            lister.entry(same_key(id)).or_insert(key);
        }
    }
    let targets: HashSet<i64> = into.values().copied().collect();
    let mut emptied = BTreeSet::new();
    for (key, ids, day) in &lists {
        let touched = |id: &Value| gone(id) || id_of(id).is_some_and(|id| targets.contains(&id));
        if !ids.iter().any(touched) {
            continue;
        }
        let mut seen = HashSet::new();
        let mut now = Vec::new();
        for id in ids {
            let id = match id_of(id).and_then(|id| into.get(&id)) {
                Some(&end) => int(end),
                None => id.clone(),
            };
            if id_of(&id).is_some_and(|id| done.hidden.contains(&id)) {
                continue;
            }
            let as_key = same_key(&id);
            if !seen.contains(&as_key) && *lister.entry(as_key.clone()).or_insert(key) == key {
                seen.insert(as_key);
                now.push(id);
            }
        }
        if !ids.is_empty() && now.is_empty() && *day {
            emptied.extend(key.parse::<i64>().ok());
        }
        if let Some(Value::Object(d)) = details.get_mut(key) {
            d.insert("ids", Value::Array(now));
        }
        changed.push(key.clone());
    }
    done.days.extend(changed);
    emptied
}

/// A Costs row's value that says nothing
fn empty(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => true,
        Some(Value::Str(s)) => s.is_empty(),
        Some(Value::Array(a)) => a.is_empty(),
        _ => false,
    }
}

/// The Costs rows once merged events are folded in, one row an event: a merged-in event's row moves to the event it
/// went into where that has none, else fills in only what that one's lacks
fn fold_costs(costs: Vec<Value>, into: &BTreeMap<i64, i64>) -> Vec<Value> {
    let event = |row: &Value| match row {
        Value::Object(row) => Some(same_key(row.get("id").unwrap_or(&Value::Null))),
        _ => None,
    };
    let folded = |row: &Value| match row {
        Value::Object(row) => row.get("id").and_then(id_of).and_then(|id| into.get(&id)),
        _ => None,
    };
    let mut own: HashMap<String, usize> = HashMap::new();
    for (n, row) in costs.iter().enumerate() {
        if let (Some(id), None) = (event(row), folded(row)) {
            own.entry(id).or_insert(n);
        }
    }
    let mut out: Vec<Option<Value>> = Vec::with_capacity(costs.len());
    let mut moving = Vec::new();
    for (n, row) in costs.into_iter().enumerate() {
        match folded(&row) {
            Some(&to) => {
                moving.push((n, to, row));
                out.push(None);
            }
            None => out.push(Some(row)),
        }
    }
    for (n, to, row) in moving {
        let Value::Object(mut row) = row else {
            continue;
        };
        let there = own.get(&same_key(&int(to))).copied();
        match there.and_then(|at| out.get_mut(at)) {
            Some(Some(Value::Object(have))) => {
                for (key, value) in row.into_iter() {
                    if key.as_str() != "id" && empty(have.get(key.as_str())) {
                        have.insert(key.as_str().to_owned(), value);
                    }
                }
            }
            _ => {
                row.insert("id", int(to));
                if let Some(slot) = out.get_mut(n) {
                    *slot = Some(Value::Object(row));
                }
                own.insert(same_key(&int(to)), n);
            }
        }
    }
    out.into_iter().flatten().collect()
}

/// Take away what is hidden or merged away
fn leave_out(
    records: &mut Records,
    done: &mut Done,
    files: Vec<(i64, String)>,
    draws: Option<&Draws>,
    work: &mut Work,
) -> Result<Applied, LogicError> {
    let mut out = Applied::default();
    hide_lab_days(records, done, draws);
    let hidden: Vec<&Event> = records
        .events
        .iter()
        .filter(|e| done.hidden.contains(&e.id))
        .collect();
    out.hidden_keys = hidden.iter().flat_map(|e| marked_keys(e)).collect();
    let off: Vec<Event> = hidden
        .into_iter()
        .filter(|e| &*e.kind == "labitem")
        .cloned()
        .collect();
    if !off.is_empty() {
        let mut details = Map::new();
        for event in &off {
            if !details.contains_key(&event.id.to_string())
                && let Some(d) = detail_of(&records.details, event.id)
            {
                details.insert(event.id.to_string(), d.clone());
            }
        }
        out.unlisted = Some(Records {
            events: off,
            details,
            ..Records::default()
        });
    }
    if files.iter().any(|(id, _)| done.gone(*id)) {
        let events: HashMap<i64, &Event> = records.events.iter().map(|e| (e.id, e)).collect();
        for (id, url) in files {
            let Some(&event) = events.get(&id) else {
                continue;
            };
            work.copy(weight_of(event))?;
            out.files.push((event.clone(), url));
        }
    }
    let mut gone: BTreeSet<i64> = done.hidden.clone();
    gone.extend(done.folded.keys());
    if gone.is_empty() {
        return Ok(out);
    }
    let into = ends(&done.folded);
    records.remove_events(&gone);
    let emptied = relist(&mut records.details, done, &into);
    records.remove_events(&emptied);
    let costs = std::mem::take(&mut records.costs);
    let shown = costs
        .into_iter()
        .filter(|row| match row {
            Value::Object(row) => !row
                .get("id")
                .and_then(id_of)
                .is_some_and(|id| done.hidden.contains(&id)),
            _ => true,
        })
        .collect();
    records.costs = fold_costs(shown, &into);
    Ok(out)
}

// ---------------------------------------------------------------- where the results of fixed dates show

/// Once what's hidden and merged is settled: each result's new time and lab day, and the dates' entries in the list
fn mark_dates(
    records: &mut Records,
    dates: &Dates<'_>,
    done: &Done,
    listed: &mut Vec<Map>,
    rows: &Rows,
    ctx: &Ctx,
    work: &mut Work,
) -> Result<(), LogicError> {
    let users: HashMap<i64, &str> = rows.users.iter().map(|u| (u.id, &*u.username)).collect();
    let into = ends(&done.folded).into_iter().collect();
    let hides = done.hid_by.iter().map(|(&id, &(how, _))| (id, how));
    let answers = Answers {
        apart: not_same(&rows.same_results),
        linked: linked(&rows.same_results),
    };
    dates
        .draws
        .mark(records, &into, &hides.collect(), &answers, ctx, work)?;
    let here: HashSet<i64> = records.events.iter().map(|e| e.id).collect();
    let mut up: HashMap<i64, i64> = HashMap::new();
    for (key, d) in records.details.iter() {
        let Value::Object(d) = d else { continue };
        if d.get("type") != Some(&text("labday")) {
            continue;
        }
        if let (Ok(day), Some(Value::Array(ids))) = (key.as_str().parse(), d.get("ids")) {
            up.extend(ids.iter().filter_map(id_of).map(|id| (id, day)));
        }
    }
    for one in &dates.dated {
        let applied = dates.applied.get(&one.row.id);
        let mut ids = IndexSet::new();
        for &id in applied.into_iter().flatten() {
            let with_day = up.get(&id).copied().into_iter().chain([id]);
            ids.extend(with_day.filter(|x| here.contains(x)));
        }
        work.spend(ids.len() + one.hits.len())?;
        let ids = if ids.is_empty() {
            one.hits.clone()
        } else {
            ids.into_iter().collect()
        };
        let found = applied.is_some();
        listed.push(rd_entry(one.row, &one.value, ids, found, &users));
    }
    Ok(())
}

// ---------------------------------------------------------------- applying

/// Apply the profile's corrections to its records and list them under "edits", each with whether it found its event and
/// the events it changed. A profile with none gets no "edits". `given`: the corrections to apply in place of the saved
/// ones, as a review does.
///
/// Records that a lookup can't be worked out for are given up with an error, and are then to be dropped.
pub fn apply(
    records: &mut Working,
    rows: &Rows,
    given: Option<&[EditRow]>,
    ctx: &Ctx,
) -> Result<Applied, LogicError> {
    // never what an import brought along
    for key in ["edits", "_hiddenKeys", "_fileRecords", "_unlisted"] {
        records.rest.remove(key);
    }
    let mut edits: Vec<&EditRow> = given.unwrap_or(&rows.edits).iter().collect();
    if edits.is_empty() {
        return Ok(Applied::default());
    }
    edits.sort_by_key(|row| row.id);
    for key in ["events", "details", "labs", "costs"] {
        if matches!(records.rest.get(key), None | Some(Value::Null)) {
            let empty = match key {
                "details" => Value::Object(Map::new()),
                _ => Value::Array(Vec::new()),
            };
            records.rest.insert(key, empty);
        }
    }
    // before a merge gives one the other's file
    let mut spent = Work::default();
    let mut files: Vec<(i64, String)> = Vec::new();
    for event in &records.events {
        if let Some(Value::Object(d)) = detail_of(&records.details, event.id)
            && matches!(d.get("type"), Some(Value::Str(kind)) if kind.as_str() == "file")
            && let Some(Value::Str(url)) = d.get("url")
        {
            // entries of one id share their details
            spent.copy(url.len())?;
            files.push((event.id, url.clone()));
        }
    }
    files.sort_by_key(|(id, _)| *id);

    let users: HashMap<i64, &str> = rows.users.iter().map(|u| (u.id, &*u.username)).collect();
    // the results' own days first: everything else goes by the records with those fixed
    let (results, edits): (Vec<&EditRow>, Vec<&EditRow>) = edits
        .into_iter()
        .partition(|row| &*row.action == "result_day");
    let mut done = Done::default();
    let (mut listed, mut before) = (Vec::new(), None);
    if !results.is_empty() {
        let again = results.iter().filter_map(|row| match &row.value {
            Some(Value::Object(value)) => match value.get("first") {
                Some(Value::Int(Int::Small(first))) => Some((row.id, *first)),
                Some(Value::Bool(first)) => Some((row.id, i64::from(*first))),
                _ => None,
            },
            _ => None,
        });
        let mut had = draws::before(&records.events, &records.details, again.collect());
        let (entries, moved) = apply_result_days(
            records,
            &results,
            &mut done.days,
            &mut had.split,
            &users,
            ctx,
            &mut spent,
        )?;
        listed = entries;
        done.moved = moved;
        before = Some(had);
    }
    let mut work = Apply {
        rows,
        ctx,
        users,
        given: given.is_some(),
        finder: Finder::of(&records.events),
        done,
        hidden: HashSet::new(),
        filed: files.iter().map(|&(id, _)| id).collect(),
        listed,
        work: spent,
    };
    let (rules, mut own): (Vec<&EditRow>, Vec<&EditRow>) =
        edits.into_iter().partition(|row| &*row.action == RULE);
    let dates = work.dates(&mut own, records, before)?;
    // in the order they were made, merges last, so a merged event's own corrections are made first
    own.sort_by_key(|row| (&*row.action == "merge", row.id));
    let merges = own.partition_point(|row| &*row.action != "merge");
    let (first, merges) = own.split_at(merges);
    for row in first {
        work.one(row, records)?;
    }
    if !merges.is_empty() {
        // what is hidden is settled: merges hide nothing more of it
        let mut hidden = Done {
            hidden: work.done.hidden.clone(),
            hid_by: work.done.hid_by.clone(),
            ..Done::default()
        };
        hide_lab_days(records, &mut hidden, dates.as_ref().map(|d| &d.draws));
        work.hidden = hidden.hidden.into_iter().collect();
    }
    for row in merges {
        work.one(row, records)?;
    }
    work.rules(&rules, records)?;

    let Apply {
        mut done,
        mut listed,
        work: mut spent,
        ..
    } = work;
    let draws = dates.as_ref().map(|d| &d.draws);
    let applied = leave_out(records, &mut done, files, draws, &mut spent)?;
    if let Some(dates) = &dates {
        mark_dates(records, dates, &done, &mut listed, rows, ctx, &mut spent)?;
    }
    days_counted(&mut records.events, &records.details, &done.days);
    if done.moved {
        records
            .events
            .sort_by_cached_key(|e| text_of(e.get("t").as_deref()));
    }
    listed.sort_by_key(|entry| entry.get("id").and_then(id_of));
    let listed = listed.into_iter().map(Value::Object).collect();
    records.rest.insert("edits", Value::Array(listed));
    Ok(applied)
}

// ---------------------------------------------------------------- the export's list

/// The corrections as an export's data.json holds them, each by the key of the event it finds. A rule for new imports
/// says the keys of the entries it moves now: `listed` are the corrections as the records list them, `imported` the
/// events as imported. Keys past [`COPIED_MOST`] are an error.
pub fn corrections(
    rows: &Rows,
    listed: &[Value],
    imported: &[Event],
) -> Result<Vec<Value>, LogicError> {
    let users: HashMap<i64, &str> = rows.users.iter().map(|u| (u.id, &*u.username)).collect();
    let mut edits: Vec<&EditRow> = rows.edits.iter().collect();
    edits.sort_by_key(|row| row.id);
    let keys: HashMap<i64, String> = imported.iter().map(|e| (e.id, key_of(e))).collect();
    let moved: HashMap<i64, &[Value]> = listed
        .iter()
        .filter_map(|entry| {
            let Value::Object(map) = entry else {
                return None;
            };
            Some((id_of(map.get("id")?)?, list(Some(entry), "ids")))
        })
        .collect();
    let mut ids = Vec::new();
    let mut out = Vec::new();
    let mut work = Work::default();
    for row in &edits {
        ids.push(row.id);
        // one that is no object is read as an empty one, and so written: a file loads no other
        let mut value = Value::Object(dict(row));
        let name = match &value {
            Value::Object(value) => by(row, value, &users),
            _ => by(row, &Map::new(), &users),
        };
        // an edit's id is another where this is loaded: how many of these it comes after
        if let Value::Object(map) = &mut value {
            let first = match map.get("first") {
                Some(Value::Int(Int::Small(n))) => Some(*n),
                Some(Value::Bool(b)) => Some(i64::from(*b)),
                _ => None,
            };
            if let Some(first) = first {
                let before = ids.partition_point(|&id| id <= first);
                map.insert("first", int(before as i64));
            }
        }
        let mut one = Map::new();
        one.insert("action", text(&row.action));
        one.insert("key", text(&row.target_key));
        one.insert("value", value);
        one.insert("at", int(row.at));
        one.insert("by", name);
        if let Some(other) = &row.other_key {
            one.insert("other", text(other));
        }
        if &*row.action == RULE
            && let Some(events) = moved.get(&row.id)
        {
            let entries = events.iter().filter_map(id_of);
            let mut theirs = Vec::new();
            for key in entries.filter_map(|id| keys.get(&id)) {
                work.copy(A_VALUE.saturating_add(key.len()))?;
                theirs.push(text(key));
            }
            one.insert("moved", Value::Array(theirs));
        }
        out.push(Value::Object(one));
    }
    Ok(out)
}
