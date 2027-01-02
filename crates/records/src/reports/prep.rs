//! Visit prep (`server/visitprep.py`, its reading side): the prep as one person sees it, what may be pulled into it,
//! the visits offered for an appointment, what the visit summary prints and what an export holds. Items are the shared
//! ones and the reader's own "Only me" ones; another person's are in no answer and no count.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{Int, Value, py_str, truthy};
use pycompat::text::{casefold, join_words};

use crate::assemble::Rev;
use crate::base::names::EDITED_DAY;
use crate::calc::ranges;
use crate::error::{Limit, LogicError, Table};
use crate::labs::map::carried;
use crate::labs::series::COPIED_MOST;
use crate::reports::summary::labs::{self, Point, Word, flag_said};
use crate::reports::summary::{
    self, Assembly, DEFAULT_DAYS, NOT_ALL, Printed, local_day, question_list, sections,
};
use crate::snapshot::ctx::{Ctx, Settings, Viewer};
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::{Rows, VisitPrepItemRow, VisitPrepRow};

pub use crate::reports::calendar::ident;

/// The newest journal entries listed as what may be pulled in
pub const JOURNAL_MOST: usize = 50;
/// The results listed as what may be pulled in
pub const RESULTS_MOST: usize = 50;
/// The days either side of an appointment's a visit with the same provider or place is offered from
pub const MATCH_DAYS: i64 = 1;
/// The visits offered at most
pub const MATCH_MOST: usize = 5;

/// A reference whose record is gone
pub const GONE: &str = "No longer in the records";
/// A result's, there still on another day than it was added with
pub const MOVED: &str = "Its date was changed; add it again";
pub const GONE_JOURNAL: &str = "No longer in the journal";

const KINDS: [&str; 5] = ["question", "note", "journal", "result", "followup"];
/// The kinds that point at a record, read live when shown
const REFS: [&str; 3] = ["journal", "result", "followup"];
/// A moved draft's line n reads as item -(row id * this + n + 1), never a row's id
const DRAFT_STEP: i64 = 10_000;
const ITEMS: &str = "visit_prep_items";
const PREPS: &str = "visit_preps";

/// An answer, and how many stored values it is made of couldn't be read. Above zero, nothing in it that is absent or
/// empty can be said to be none.
#[derive(Clone, PartialEq)]
pub struct Answer<T> {
    pub body: T,
    pub left_out: u64,
}

/// The type's name only: it holds what a person wrote
impl<T> fmt::Debug for Answer<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Answer")
    }
}

/// What one person's visit prep is read from. `viewer.user` is who reads; whether they may see the profile is the
/// caller's to check, as is `viewer`'s time zone being theirs or else the server's. `rows` are the profile's and `rev`
/// gives a row's version by its table and number.
#[derive(Clone, Copy)]
pub struct Prep<'a> {
    pub records: Assembly<'a>,
    pub rows: &'a Rows,
    pub viewer: Viewer<'a>,
    pub ctx: &'a Ctx<'a>,
    pub rev: &'a Rev<'a>,
}

// ---------------------------------------------------------------- values

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn count(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Map {
    let mut map = Map::new();
    for (key, value) in pairs {
        map.insert(key, value);
    }
    map
}

/// `map.get(key)`, null where there is none
fn held(map: &Map, key: &str) -> Value {
    map.get(key).cloned().unwrap_or(Value::Null)
}

/// `map.get(key) or other`
fn or(map: &Map, key: &str, other: &str) -> Value {
    let found = map.get(key).filter(|v| truthy(v));
    found.cloned().unwrap_or_else(|| text(other))
}

/// `str(value or "")`
fn said(value: Option<&Value>) -> String {
    value.filter(|v| truthy(v)).map_or_else(String::new, py_str)
}

fn as_str(value: Option<&Value>) -> Option<&str> {
    match value {
        Some(Value::Str(s)) => Some(s),
        _ => None,
    }
}

fn as_object(value: Option<&Value>) -> Option<&Map> {
    match value {
        Some(Value::Object(map)) => Some(map),
        _ => None,
    }
}

/// A journal entry's or follow-up's id in a reference: only a whole number is one
fn id_of(reference: Option<&Value>) -> Option<i64> {
    match as_object(reference)?.get("id") {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

/// The bytes that may still be copied from one record or appointment into the many items that point at it
struct Copies(usize);

impl Copies {
    fn take(&mut self, map: &Map) -> Result<(), LogicError> {
        let mut bytes = 0_usize;
        let mut open: Vec<&Value> = Vec::new();
        for (key, value) in map.iter() {
            bytes = bytes.saturating_add(key.as_str().len() + 8);
            open.push(value);
        }
        while let Some(value) = open.pop() {
            match value {
                Value::Str(s) => bytes = bytes.saturating_add(s.len()),
                Value::Array(items) => {
                    bytes = bytes.saturating_add(items.len().saturating_mul(8));
                    open.extend(items);
                }
                Value::Object(map) => {
                    for (key, value) in map.iter() {
                        bytes = bytes.saturating_add(key.as_str().len() + 8);
                        open.push(value);
                    }
                }
                _ => {}
            }
        }
        let left = self.0.checked_sub(bytes);
        self.0 = left.ok_or(LogicError::TooMuch(Limit::Copies))?;
        Ok(())
    }
}

// ---------------------------------------------------------------- whose items, and what can't be read

/// The one rule of which items a person sees: the shared ones and their own "Only me" ones, by place, then id
fn visible(rows: &Rows, reader: Option<i64>) -> Vec<&VisitPrepItemRow> {
    let all = rows.visit_prep_items.iter();
    let mut seen: Vec<_> = all
        .filter(|r| r.private_to.is_none() || r.private_to == reader)
        .collect();
    seen.sort_by_key(|r| (r.position, r.id));
    seen
}

/// The preps whose bodies can be read
fn preps(rows: &Rows) -> impl Iterator<Item = (&VisitPrepRow, &Map)> {
    let all = rows.visit_preps.iter();
    all.filter_map(|r| as_object(Some(&r.body)).map(|body| (r, body)))
}

fn unread(rows: &Rows, table: &str, columns: &[&str]) -> u64 {
    let of = rows.unread.iter();
    let of = of.filter(|(t, c, _)| *t == table && columns.contains(c));
    of.fold(0, |sum, (_, _, n)| sum.saturating_add(n))
}

/// The marks of an item a load drops the row for when it can't read one
const ITEM_MARKS: [&str; 4] = ["id", "prep_id", "profile_id", "private_to"];

/// Whether a reference names what its kind is looked up by
fn names(kind: &str, reference: &Map) -> bool {
    let is_text = |key| as_str(reference.get(key)).is_some();
    match kind {
        "result" => {
            let day = match reference.get("d") {
                // one whose date was fixed may have the day it was added with alone
                None | Some(Value::Null) => is_text("was"),
                Some(_) => is_text("d"),
            };
            is_text("name") && is_text("unit") && day
        }
        _ => matches!(reference.get("id"), Some(Value::Int(Int::Small(_)))),
    }
}

/// Whether something of a visible item can't be shown
fn damaged(row: &VisitPrepItemRow) -> bool {
    match &row.body {
        Value::Object(b) => {
            let kind = as_str(b.get("kind")).filter(|kind| KINDS.contains(kind));
            kind.is_none_or(|kind| {
                REFS.contains(&kind)
                    && match b.get("ref") {
                        None | Some(Value::Null) => false,
                        Some(Value::Object(reference)) => !names(kind, reference),
                        Some(_) => true,
                    }
            })
        }
        // a moved questions draft, which only the general prep has
        Value::Str(_) => row.prep_id.is_some(),
        _ => true,
    }
}

/// How many of the prep's own values this person would have and can't: their items and the shared ones, the preps,
/// and the items whose marks leave them to no one
fn prep_damage(rows: &Rows, reader: Option<i64>) -> u64 {
    let there: HashSet<i64> = rows.visit_preps.iter().map(|r| r.id).collect();
    let items = visible(rows, reader).into_iter();
    // one of a prep that isn't there is in no list
    let items = items.filter(|r| damaged(r) || r.prep_id.is_some_and(|id| !there.contains(&id)));
    let whole = preps(rows).filter(|(_, body)| as_object(body.get("appt")).is_some());
    let bad_preps = rows.visit_preps.len() - whole.count();
    count(items.count())
        .saturating_add(count(bad_preps))
        .saturating_add(unread(rows, ITEMS, &ITEM_MARKS))
}

// ---------------------------------------------------------------- appointments

/// The records' appointments from today on, by identifier: read from the imports' own lists, in the imports' order
fn live<'a>(rows: &'a Rows, today: &str, zone: &pycompat::zone::Zone) -> HashMap<String, &'a Map> {
    let mut imports: Vec<_> = rows.imports.iter().collect();
    imports.sort_by_key(|i| i.id);
    let mut out = HashMap::new();
    for import in imports {
        let listed = as_object(Some(&import.meta)).and_then(|m| m.get("upcoming"));
        let Some(Value::Array(listed)) = listed else {
            continue;
        };
        for u in listed {
            let Value::Object(u) = u else { continue };
            let day = local_day(&held(u, "t"), zone);
            if day.is_some_and(|d| d.as_str() >= today) {
                out.entry(ident(u)).or_insert(u);
            }
        }
    }
    out
}

/// A prep's appointment as shown, and its status: as the upcoming list has it now while it's there, else as the prep
/// kept it
fn appointment(
    snapshot: Option<&Value>,
    live: &HashMap<String, &Map>,
    today: &str,
    zone: &pycompat::zone::Zone,
) -> (Map, &'static str) {
    let none = Map::new();
    let snapshot = as_object(snapshot).unwrap_or(&none);
    let found = as_str(snapshot.get("ident")).and_then(|id| Some((id, *live.get(id)?)));
    if let Some((id, u)) = found {
        let shown = object([
            ("ident", text(id)),
            ("t", held(u, "t")),
            ("title", text(said(u.get("title")))),
            ("who", text(said(u.get("who")))),
            ("where", text(said(u.get("where")))),
        ]);
        return (shown, "upcoming");
    }
    let mut shown = Map::new();
    for key in ["ident", "t", "title", "who", "where"] {
        shown.insert(key, held(snapshot, key));
    }
    let day = local_day(&held(&shown, "t"), zone);
    let past = day.as_deref().unwrap_or("9999") < today;
    (shown, if past { "past" } else { "missing" })
}

// ---------------------------------------------------------------- items

fn item(row: &VisitPrepItemRow, body: &Map, user: i64, rev: &Rev<'_>) -> Map {
    object([
        ("id", int(row.id)),
        ("kind", held(body, "kind")),
        ("text", or(body, "text", "")),
        ("ref", held(body, "ref")),
        ("state", or(body, "state", "open")),
        ("answer", or(body, "answer", "")),
        ("followup", held(body, "followup")),
        ("carried_from", held(body, "carried_from")),
        ("private", Value::Bool(row.private_to.is_some())),
        ("mine", Value::Bool(row.created_by == Some(user))),
        ("position", int(row.position)),
        ("by", text(&*row.created_name)),
        ("at", int(row.created)),
        ("changed", row.changed.map_or(Value::Null, int)),
        (
            "changed_by",
            row.changed_name.as_deref().map_or(Value::Null, text),
        ),
        ("rev", text(rev(Table(ITEMS), row.id))),
    ])
}

/// A moved questions draft as its lines, one question each, its writer's alone, ids below 0
fn draft(row: &VisitPrepItemRow, words: &str, user: i64, rev: &Rev<'_>) -> Vec<Map> {
    let lines = question_list(words, None).into_iter().zip(0_i64..);
    let line = |(question, n): (String, i64)| {
        let id = row.id.saturating_mul(DRAFT_STEP).saturating_add(n + 1);
        object([
            ("id", int(id.saturating_neg())),
            ("kind", text("question")),
            ("text", text(question)),
            ("ref", Value::Null),
            ("state", text("open")),
            ("answer", text("")),
            ("followup", Value::Null),
            ("carried_from", Value::Null),
            ("private", Value::Bool(true)),
            ("mine", Value::Bool(row.created_by == Some(user))),
            ("draft", Value::Bool(true)),
            ("position", int(0)),
            ("by", text(&*row.created_name)),
            ("at", int(row.created)),
            ("changed", row.changed.map_or(Value::Null, int)),
            (
                "changed_by",
                row.changed_name.as_deref().map_or(Value::Null, text),
            ),
            ("rev", text(rev(Table(ITEMS), row.id))),
        ])
    };
    lines.map(line).collect()
}

// ---------------------------------------------------------------- references

/// The days the results whose dates were fixed were imported with, by their test and their time now
fn moved(records: Option<&Records>) -> HashMap<(&str, String), &Value> {
    let mut out = HashMap::new();
    for s in records.map_or(&[][..], |r| &r.labs) {
        let Some(marks) = as_object(s.rest.get(EDITED_DAY)) else {
            continue;
        };
        for (key, mark) in marks.iter() {
            let key = key.as_str();
            let (words, n) = match key.strip_prefix('t') {
                Some(n) => (true, n),
                None => (false, key),
            };
            let Some(mark) = as_object(Some(mark)) else {
                continue;
            };
            let digits = n.bytes().all(|b| b.is_ascii_digit());
            let Some(n) = n.parse::<usize>().ok().filter(|_| digits) else {
                continue;
            };
            let time = match (words, s.rest.get("txt")) {
                (false, _) => s.points.get(n).map(|p| p.t.to_string()),
                (true, Some(Value::Array(txt))) => match txt.get(n) {
                    Some(Value::Array(result)) => result.first().map(py_str),
                    _ => None,
                },
                _ => None,
            };
            if let (Some(time), Some(was)) = (time, mark.get("was")) {
                out.insert((&*s.name, time), was);
            }
        }
    }
    out
}

/// One test's results by the days a reference may name
struct Days<'a, T> {
    /// By the day as written, and by the day a result whose date was fixed was imported with
    written: HashMap<&'a str, &'a T>,
    before: HashMap<&'a str, &'a T>,
    /// Every day one was added with
    added: HashSet<&'a str>,
}

impl<'a, T> Days<'a, T> {
    /// `results` in the order they are chosen from: the first of a day stands for it. `was` is the day a result whose
    /// date is fixed was imported with.
    fn of(
        results: impl Iterator<Item = &'a T>,
        day: impl Fn(&'a T) -> &'a str,
        was: impl Fn(&'a T) -> Option<&'a Value>,
    ) -> Days<'a, T> {
        let mut days = Days {
            written: HashMap::new(),
            before: HashMap::new(),
            added: HashSet::new(),
        };
        for result in results {
            let (written, was) = (day(result), was(result));
            days.written.entry(written).or_insert(result);
            if let Some(Value::Str(was)) = was {
                days.before.entry(was).or_insert(result);
            }
            match was.filter(|was| truthy(was)) {
                Some(Value::Str(was)) => days.added.insert(was),
                Some(_) => false,
                None => days.added.insert(written),
            };
        }
        days
    }

    /// The result of `day`, and what an item says whose result isn't there
    fn find(&self, day: Option<&str>) -> Option<&'a T> {
        let day = day?;
        let fixed = || self.before.get(day).filter(|_| !day.is_empty());
        self.written.get(day).or_else(fixed).copied()
    }

    fn gone(&self, added: Option<&str>) -> &'static str {
        match added {
            Some(day) if self.added.contains(day) => MOVED,
            _ => GONE,
        }
    }
}

/// The records a result's reference is read from, each test's days indexed once
struct Results<'a> {
    series: &'a labs::Series,
    words: IndexMap<std::rc::Rc<str>, Vec<Word>>,
    moved: &'a HashMap<(&'a str, String), &'a Value>,
}

/// A journal entry's or follow-up's body by id, where it can be read
fn entries<'a>(all: impl Iterator<Item = (i64, &'a Value)>) -> HashMap<i64, &'a Map> {
    all.filter_map(|(id, body)| Some((id, as_object(Some(body))?)))
        .collect()
}

/// `{"on"}` where the day it was for the reader isn't the day as written, and `{"ahead"}` for one dated after today
fn reading(target: &mut Map, on: &str, written: &str, today: &str) {
    if on != written {
        target.insert("on", text(on));
    }
    if on > today {
        target.insert("ahead", Value::Bool(true));
    }
}

fn point_target(name: &str, unit: &str, day: &str, p: &Point, today: &str) -> Map {
    let mut target = object([
        ("name", text(name)),
        ("unit", text(unit)),
        ("d", text(day)),
        ("value", text(p.value_text())),
        ("range", text(p.range_text())),
        ("flag", p.out_of_range().map_or(Value::Null, text)),
    ]);
    reading(&mut target, &p.day, day, today);
    target
}

fn word_target(name: &str, day: &str, w: &Word, today: &str) -> Map {
    let mut target = object([
        ("name", text(name)),
        ("unit", text("")),
        ("d", text(day)),
        ("value", text(&*w.text)),
        ("range", text(&*w.range)),
        ("flag", flag_said(&w.flag).map_or(Value::Null, text)),
    ]);
    reading(&mut target, &w.day, day, today);
    target
}

impl Prep<'_> {
    fn records(&self) -> Option<&Records> {
        summary::Read::of(self.records).records
    }

    fn settings(&self) -> Settings {
        let joined = summary::Read::of(self.records).joined;
        carried(self.viewer.settings.clone(), joined)
    }

    fn today(&self) -> Date {
        summary::today(&self.viewer, self.ctx)
    }

    /// How many stored values that this person's prep would take couldn't be read
    fn left_out(&self, settings: &Settings) -> u64 {
        let read = summary::Read::of(self.records);
        let wants = |id: &str| id == "out_of_range";
        let rows = self.rows;
        // the preps, journal entries and follow-ups that can't be read are counted here, by what they hold
        let all = summary::passed_over(read, rows, settings, &wants)
            .saturating_sub(unread(rows, PREPS, &["body"]))
            .saturating_sub(unread(rows, "journal", &["body"]))
            .saturating_sub(unread(rows, "followups", &["body"]));
        let journal = rows.journal.iter().map(|r| &r.body);
        let lists = journal.chain(rows.followups.iter().map(|r| &r.body));
        let lists = lists.filter(|body| as_object(Some(body)).is_none()).count();
        let zone = self.viewer.zone;
        let entries = rows.journal.iter().filter_map(|r| as_object(Some(&r.body)));
        let untimed = entries.filter(|e| local_day(&held(e, "t"), zone).is_none());
        let lists = lists.saturating_add(untimed.count());
        let undated = read.passed.and(read.records).map_or(0, |r| {
            sections::undated_upcoming(r, zone) + sections::undated_visits(r, zone)
        });
        all.saturating_add(count(lists + undated))
            .saturating_add(prep_damage(rows, Some(self.viewer.user)))
    }

    /// The items this person sees, of the general prep (none) and of each prep, in their own places
    fn lists(&self) -> BTreeMap<Option<i64>, Vec<Map>> {
        let user = self.viewer.user;
        let mut out: BTreeMap<Option<i64>, Vec<Map>> = BTreeMap::new();
        for row in visible(self.rows, Some(user)) {
            match &row.body {
                Value::Str(words) if row.prep_id.is_none() => {
                    let lines = draft(row, words, user, self.rev);
                    out.entry(None).or_default().extend(lines);
                }
                Value::Object(body) => {
                    let one = item(row, body, user, self.rev);
                    out.entry(row.prep_id).or_default().push(one);
                }
                _ => {}
            }
        }
        // a place in this person's own list: the stored one would leave a gap where another's item is
        for list in out.values_mut() {
            for (place, item) in (0_i64..).zip(list) {
                item.insert("position", int(place));
            }
        }
        out
    }

    /// Gives each reference item its "target", read live, or none with "gone" said. A result's is left unread with
    /// `results` false. With `left_out` above zero nothing is said to be gone.
    fn resolve<'i>(
        &self,
        items: impl Iterator<Item = &'i mut Map>,
        results: bool,
        settings: &Settings,
        left_out: u64,
        copies: &mut Copies,
    ) -> Result<(), LogicError> {
        let kind_of = |i: &Map| as_str(i.get("kind")).and_then(|k| REFS.iter().find(|r| **r == k));
        let items: Vec<(&mut Map, &str)> = items
            .filter_map(|i| {
                let kind = *kind_of(i)?;
                (results || kind != "result").then_some((i, kind))
            })
            .collect();
        if items.is_empty() {
            return Ok(());
        }
        let journal = entries(self.rows.journal.iter().map(|r| (r.id, &r.body)));
        let followups = entries(self.rows.followups.iter().map(|r| (r.id, &r.body)));
        let wanted = items.iter().any(|(_, kind)| *kind == "result");
        let records = self.records().filter(|_| wanted);
        let zone = self.viewer.zone;
        let series = labs::series(records, &ranges::config(settings), zone, None);
        let fixed = moved(records);
        let read = Results {
            series: &series,
            words: labs::words(records, zone),
            moved: &fixed,
        };
        let today = self.today().isoformat();
        let mut points: HashMap<(&str, &str), Days<'_, Point>> = HashMap::new();
        let mut words: HashMap<&str, Days<'_, Word>> = HashMap::new();
        for (item, kind) in items {
            let null = Map::new();
            let reference = as_object(item.get("ref")).unwrap_or(&null).clone();
            let mut gone = None;
            let target = match kind {
                "journal" => {
                    gone = Some(GONE_JOURNAL);
                    let found = id_of(item.get("ref")).and_then(|id| journal.get(&id));
                    found.map(|e| {
                        object([
                            ("kind", held(e, "kind")),
                            ("t", held(e, "t")),
                            ("title", or(e, "title", "")),
                            ("severity", held(e, "severity")),
                        ])
                    })
                }
                "followup" => {
                    gone = Some(GONE);
                    let found = id_of(item.get("ref")).and_then(|id| followups.get(&id));
                    found.map(|f| {
                        let done = f.get("done").is_some_and(truthy);
                        object([
                            ("text", held(f, "text")),
                            ("due", held(f, "due")),
                            ("done", Value::Bool(done)),
                        ])
                    })
                }
                _ => {
                    let name = as_str(reference.get("name"));
                    let day = as_str(reference.get("d"));
                    let added = as_str(reference.get("was"));
                    if reference.get("words") == Some(&Value::Bool(true)) {
                        let test = name.and_then(|n| read.words.get_key_value(n));
                        let found = test.map(|(name, said)| {
                            let of = words
                                .entry(name)
                                .or_insert_with(|| words_days(name, said, read.moved));
                            (name, of)
                        });
                        let target = found.as_ref().and_then(|(name, of)| {
                            let w = of.find(day)?;
                            Some(word_target(name, day?, w, &today))
                        });
                        if target.is_none() {
                            gone = Some(found.map_or(GONE, |(_, of)| of.gone(added)));
                        }
                        target
                    } else {
                        let unit = as_str(reference.get("unit"));
                        let test = name.and_then(|name| {
                            let (name, units) = read.series.get_key_value(name)?;
                            let of = units.iter().find(|u| Some(&*u.unit) == unit)?;
                            Some((&**name, of))
                        });
                        let found = test.map(|(name, of)| {
                            let days = points.entry((name, &of.unit)).or_insert_with(|| {
                                Days::of(
                                    of.points.iter().rev(),
                                    |p| &p.written,
                                    |p| read.moved.get(&(name, py_str(&p.at))).copied(),
                                )
                            });
                            (name, &*of.unit, days)
                        });
                        let target = found.as_ref().and_then(|(name, unit, days)| {
                            let p = days.find(day)?;
                            Some(point_target(name, unit, day?, p, &today))
                        });
                        if target.is_none() {
                            gone = Some(found.map_or(GONE, |(_, _, days)| days.gone(added)));
                        }
                        target
                    }
                }
            };
            if let Some(target) = &target {
                copies.take(target)?;
            }
            let gone = gone.filter(|_| target.is_none());
            let gone = gone.map(|gone| if left_out > 0 { NOT_ALL } else { gone });
            let target = target.map_or(Value::Null, Value::Object);
            // the server's order of the two keys: "gone" comes first for a result given as a number
            let number = kind == "result" && reference.get("words") != Some(&Value::Bool(true));
            if !number {
                item.insert("target", target.clone());
            }
            if let Some(gone) = gone {
                item.insert("gone", text(gone));
            }
            item.insert("target", target);
        }
        Ok(())
    }

    /// `{"role", "only_me", "general": {"items"}, "preps"}`. With `results` false a result's reference is left unread
    /// and the answer says "light".
    pub fn view(&self, role: &str, results: bool) -> Result<Answer<Map>, LogicError> {
        let settings = self.settings();
        let left_out = self.left_out(&settings);
        let today = self.today().isoformat();
        let zone = self.viewer.zone;
        let mut lists = self.lists();
        let mut copies = Copies(COPIED_MOST);
        let all = lists.values_mut().flatten();
        self.resolve(all, results, &settings, left_out, &mut copies)?;
        let mut items = |prep: Option<i64>| {
            let list = lists.remove(&prep).unwrap_or_default().into_iter();
            Value::Array(list.map(Value::Object).collect())
        };
        let general = object([("items", items(None))]);
        let live = match self.rows.visit_preps.is_empty() {
            true => HashMap::new(),
            false => live(self.rows, &today, zone),
        };
        let mut out = Vec::new();
        for (row, body) in preps(self.rows) {
            let (shown, status) = appointment(body.get("appt"), &live, &today, zone);
            copies.take(&shown)?;
            let order = (py_str(&held(&shown, "t")), row.id);
            let done = body.get("done").is_some_and(truthy);
            let prep = object([
                ("id", int(row.id)),
                ("appt", Value::Object(shown)),
                ("status", text(status)),
                ("visit", held(body, "visit")),
                ("done", Value::Bool(done)),
                ("done_at", held(body, "done_at")),
                ("by", text(&*row.created_name)),
                ("at", int(row.created)),
                ("changed", row.changed.map_or(Value::Null, int)),
                (
                    "changed_by",
                    row.changed_name.as_deref().map_or(Value::Null, text),
                ),
                ("rev", text((self.rev)(Table(PREPS), row.id))),
                ("items", items(Some(row.id))),
            ]);
            out.push((order, Value::Object(prep)));
        }
        out.sort_by(|a, b| a.0.cmp(&b.0));
        let only_me = only_me(self.rows, self.viewer.user, role);
        let mut body = object([
            ("role", text(role)),
            ("only_me", Value::Bool(only_me)),
            ("general", Value::Object(general)),
            (
                "preps",
                Value::Array(out.into_iter().map(|p| p.1).collect()),
            ),
        ]);
        if !results {
            body.insert("light", Value::Bool(true));
        }
        Ok(Answer { body, left_out })
    }

    /// The appointment a prep is for, as shown, and its status; None where there is no such prep
    fn of_prep(&self, id: i64, today: &str) -> Result<Option<(Map, &'static str)>, LogicError> {
        let Some((_, body)) = preps(self.rows).find(|(row, _)| row.id == id) else {
            // one that is there and can't be read isn't said to be gone
            return match self.rows.visit_preps.iter().any(|row| row.id == id) {
                true => Err(LogicError::Unreadable(Table(PREPS))),
                false => Ok(None),
            };
        };
        let zone = self.viewer.zone;
        let live = live(self.rows, today, zone);
        Ok(Some(appointment(body.get("appt"), &live, today, zone)))
    }

    /// What may be pulled into a prep (none: the general one) since the last visit: `{"since", "journal",
    /// "journal_more", "results", "results_more", "followups"}`. None where there is no such prep.
    pub fn candidates(&self, prep: Option<i64>) -> Result<Option<Answer<Map>>, LogicError> {
        let settings = self.settings();
        let left_out = self.left_out(&settings);
        let zone = self.viewer.zone;
        let now = self.today().isoformat();
        let mut day = now.clone();
        if let Some(id) = prep {
            let Some((shown, _)) = self.of_prep(id, &now)? else {
                return Ok(None);
            };
            if let Some(theirs) = local_day(&held(&shown, "t"), zone) {
                day = day.min(theirs);
            }
        }
        let records = self.records();
        let (since, visit) = match sections::visits(records, &day, zone).first() {
            Some(visit) => (py_str(&held(visit, "date")), true),
            None => {
                let from = Date::parse(&day).ok_or(LogicError::Clock)?.ordinal() - DEFAULT_DAYS;
                let from = Date::from_ordinal(from).ok_or(LogicError::Clock)?;
                (from.isoformat(), false)
            }
        };
        let mut have = Have::default();
        for row in visible(self.rows, Some(self.viewer.user)) {
            if let Some(body) = as_object(Some(&row.body)).filter(|_| row.prep_id == prep) {
                have.add(body);
            }
        }
        let (journal, journal_more) = self.journal_since(&since, &have);
        let (results, results_more) = self.results_since(&since, &now, &settings, &have);
        let followups = self.open_followups(&have);
        let mut from = object([("date", text(since)), ("visit", Value::Bool(visit))]);
        if !visit {
            from.insert("days", int(DEFAULT_DAYS));
        }
        let body = object([
            ("since", Value::Object(from)),
            ("journal", Value::Array(journal)),
            (
                "journal_more",
                Value::Int(Int::Small(i64::try_from(journal_more).unwrap_or(i64::MAX))),
            ),
            ("results", Value::Array(results)),
            (
                "results_more",
                Value::Int(Int::Small(i64::try_from(results_more).unwrap_or(i64::MAX))),
            ),
            ("followups", Value::Array(followups)),
        ]);
        Ok(Some(Answer { body, left_out }))
    }

    /// The journal's entries after `since`, newest first, and how many more than are listed there are
    fn journal_since(&self, since: &str, have: &Have) -> (Vec<Value>, usize) {
        let zone = self.viewer.zone;
        let all = self.rows.journal.iter();
        let mut after: Vec<_> = all
            .filter_map(|r| {
                let e = as_object(Some(&r.body))?;
                let t = held(e, "t");
                local_day(&t, zone).filter(|d| d.as_str() > since)?;
                Some(((py_str(&t), r.id), e))
            })
            .collect();
        after.sort_by(|a, b| b.0.cmp(&a.0));
        let more = after.len().saturating_sub(JOURNAL_MOST);
        let listed = after.into_iter().take(JOURNAL_MOST).map(|((_, id), e)| {
            Value::Object(object([
                ("id", int(id)),
                ("kind", held(e, "kind")),
                ("t", held(e, "t")),
                ("title", or(e, "title", "")),
                ("severity", held(e, "severity")),
                ("in", Value::Bool(have.journal.contains(&id))),
            ]))
        });
        (listed.collect(), more)
    }

    /// One result for each test and unit with one after `since`: its newest flagged one, else its newest, the flagged
    /// first; and how many more than are listed there are
    fn results_since(
        &self,
        since: &str,
        now: &str,
        settings: &Settings,
        have: &Have,
    ) -> (Vec<Value>, usize) {
        let records = self.records();
        let zone = self.viewer.zone;
        let series = labs::series(records, &ranges::config(settings), zone, Some(now));
        let picks: Vec<&str> = match settings.get("overview.keyLabs") {
            Some(Value::Array(list)) => list.iter().filter_map(|v| as_str(Some(v))).collect(),
            _ => Vec::new(),
        };
        let key_labs: HashSet<&str> = labs::picked(&series, &picks).into_iter().collect();
        let fixed = moved(records);
        let words = labs::words(records, zone);
        let mut found = Vec::new();
        for unit in labs::each(&series) {
            let recent: Vec<&Point> = unit
                .points
                .iter()
                .filter(|p| p.day.as_str() > since)
                .collect();
            let flagged: Vec<&Point> = recent
                .iter()
                .copied()
                .filter(|p| p.out_of_range().is_some())
                .collect();
            let from = if flagged.is_empty() {
                &recent
            } else {
                &flagged
            };
            // read as a reference to that day reads it: the newest result of the day
            let Some(day) = labs::latest(from, |p| &p.day, now).map(|p| &p.written) else {
                continue;
            };
            let Some(p) = recent.iter().rev().find(|p| p.written == *day) else {
                continue;
            };
            found.push(Found {
                name: &unit.name,
                unit: &unit.unit,
                day: &p.written,
                on: &p.day,
                at: &p.at,
                result: Listed::Number(p),
            });
        }
        for (name, said) in &words {
            let recent: Vec<&Word> = said.iter().filter(|w| w.day.as_str() > since).collect();
            let flagged: Vec<&Word> = recent
                .iter()
                .copied()
                .filter(|w| !w.flag.is_empty())
                .collect();
            let from = if flagged.is_empty() {
                &recent
            } else {
                &flagged
            };
            let Some(day) = labs::latest(from, |w| &w.day, now).map(|w| &w.written) else {
                continue;
            };
            let on_day = || recent.iter().rev().filter(|w| w.written == *day);
            let Some(w) = on_day()
                .find(|w| !w.flag.is_empty())
                .or_else(|| on_day().next())
            else {
                continue;
            };
            found.push(Found {
                name,
                unit: "",
                day: &w.written,
                on: &w.day,
                at: &w.at,
                result: Listed::Words(w),
            });
        }
        // by name, then the newest first with those dated ahead after them, then the key labs first, then the flagged
        found.sort_by_cached_key(|f| casefold(f.name));
        found.sort_by(|a, b| (b.on.as_str() <= now, b.on).cmp(&(a.on.as_str() <= now, a.on)));
        found.sort_by_key(|f| !key_labs.contains(f.name));
        found.sort_by_key(|f| !f.flagged());
        let more = found.len().saturating_sub(RESULTS_MOST);
        let listed = found.into_iter().take(RESULTS_MOST).map(|f| {
            let (value, range, flag) = match f.result {
                Listed::Number(p) => (p.value_text(), p.range_text(), p.out_of_range()),
                Listed::Words(w) => (w.text.clone(), w.range.clone(), flag_said(&w.flag)),
            };
            let words = matches!(f.result, Listed::Words(_));
            let mut one = object([
                ("name", text(f.name)),
                ("unit", text(f.unit)),
                ("d", text(f.day.as_str())),
            ]);
            reading(&mut one, f.on, f.day, now);
            one.insert("value", text(value));
            one.insert("range", text(range));
            one.insert("flag", flag.map_or(Value::Null, text));
            if words {
                one.insert("words", Value::Bool(true));
            }
            let was = fixed.get(&(f.name, py_str(f.at))).copied();
            one.insert(
                "in",
                Value::Bool(have.result(f.name, f.unit, f.day, was, words)),
            );
            Value::Object(one)
        });
        (listed.collect(), more)
    }

    /// The follow-ups not done, those with a due day first
    fn open_followups(&self, have: &Have) -> Vec<Value> {
        let all = self.rows.followups.iter();
        let mut open: Vec<_> = all
            .filter_map(|r| {
                let f = as_object(Some(&r.body))?;
                if f.get("done").is_some_and(truthy) {
                    return None;
                }
                let due = f.get("due");
                let order = (!due.is_some_and(truthy), said(due), r.id);
                Some((order, f))
            })
            .collect();
        open.sort_by(|a, b| a.0.cmp(&b.0));
        let listed = open.into_iter().map(|((_, _, id), f)| {
            Value::Object(object([
                ("id", int(id)),
                ("text", or(f, "text", "")),
                ("due", held(f, "due")),
                ("in", Value::Bool(have.followups.contains(&id))),
            ]))
        });
        listed.collect()
    }

    /// The visits a past appointment may have been, offered, never set: `[{"id", "t", "title", "who", "where"}]`.
    /// None where there is no such prep.
    pub fn offers(&self, prep: i64) -> Result<Option<Answer<Vec<Value>>>, LogicError> {
        let settings = self.settings();
        let left_out = self.left_out(&settings);
        let today = self.today();
        let Some((shown, status)) = self.of_prep(prep, &today.isoformat())? else {
            return Ok(None);
        };
        let body = match self.records().filter(|_| status == "past") {
            Some(records) => self.matches(records, &shown)?,
            None => Vec::new(),
        };
        Ok(Some(Answer { body, left_out }))
    }

    /// A visit on the appointment's day, or within [`MATCH_DAYS`] of it with the same provider or place: the same day
    /// first, then the nearest, then by time
    fn matches(&self, records: &Records, shown: &Map) -> Result<Vec<Value>, LogicError> {
        let zone = self.viewer.zone;
        let day = local_day(&held(shown, "t"), zone);
        // (a past appointment has a day, before today)
        let Some(day) = day else {
            return Ok(Vec::new());
        };
        let from = Date::parse(&day).ok_or(LogicError::Clock)?.ordinal();
        let spaced = |v: Option<&Value>| join_words(&said(v));
        let [who, place] = ["who", "where"].map(|k| casefold(&spaced(shown.get(k))));
        let mut found = Vec::new();
        for e in &records.events {
            if &*e.kind != "visit" || e.rest.get("hidden").is_some_and(truthy) {
                continue;
            }
            let t = e.get("t").map_or(Value::Null, |t| t.into_owned());
            let Some(theirs) = local_day(&t, zone) else {
                continue;
            };
            let Some(gap) = Date::parse(&theirs).map(|d| (d.ordinal() - from).abs()) else {
                continue;
            };
            let detail = as_object(records.details.get(&e.id.to_string()));
            let of = |key| spaced(detail.and_then(|d| d.get(key)));
            let same = |a: &str, key| !a.is_empty() && *a == casefold(&of(key));
            let near = gap <= MATCH_DAYS && (same(&who, "who") || same(&place, "where"));
            if gap == 0 || near {
                found.push(((gap, py_str(&t), e.id), theirs, e, detail));
            }
        }
        found.sort_by(|a, b| a.0.cmp(&b.0));
        let offered = found.into_iter().take(MATCH_MOST);
        let offered = offered.map(|((_, _, id), day, e, detail)| {
            let title = e.get("title").filter(|t| truthy(t));
            let title = title.map_or_else(|| "Visit".to_owned(), |t| py_str(&t));
            let of = |key| text(spaced(detail.and_then(|d| d.get(key))));
            let one = object([
                ("id", int(id)),
                ("t", text(day)),
                ("title", text(title)),
                ("who", of("who")),
                ("where", of("where")),
            ]);
            Value::Object(one)
        });
        Ok(offered.collect())
    }

    /// What the visit summary prints of the prep of the appointment with this identifier, or with none the general one:
    /// `{"questions": [{"text", "answer"?}], "notes": [{"text"}], "mention": [{"kind", "target", "gone", "text"}]}`
    pub fn print_rows(&self, appointment_ident: Option<&str>) -> Result<Printed, LogicError> {
        let settings = self.settings();
        let left_out = self.left_out(&settings);
        let mut lists = self.lists();
        let chosen = match appointment_ident {
            None => Some(None),
            Some(wanted) => {
                let zone = self.viewer.zone;
                let today = self.today().isoformat();
                let live = live(self.rows, &today, zone);
                let of = preps(self.rows).filter_map(|(row, body)| {
                    let kept = as_object(body.get("appt"))?;
                    (as_str(kept.get("ident")) == Some(wanted)).then(|| {
                        let (shown, _) = appointment(body.get("appt"), &live, &today, zone);
                        (py_str(&held(&shown, "t")), row.id)
                    })
                });
                of.min().map(|(_, id)| Some(id))
            }
        };
        let mut items = chosen
            .and_then(|prep| lists.remove(&prep))
            .unwrap_or_default();
        let mut copies = Copies(COPIED_MOST);
        self.resolve(items.iter_mut(), true, &settings, left_out, &mut copies)?;
        let (mut questions, mut notes, mut mention) = (Vec::new(), Vec::new(), Vec::new());
        for i in &items {
            match as_str(i.get("kind")) {
                Some("question") => {
                    let mut one = object([("text", held(i, "text"))]);
                    let answer = i.get("answer").filter(|a| truthy(a));
                    if let Some(answer) = answer.filter(|_| as_str(i.get("state")) == Some("asked"))
                    {
                        one.insert("answer", answer.clone());
                    }
                    questions.push(Value::Object(one));
                }
                Some("note") => notes.push(Value::Object(object([("text", held(i, "text"))]))),
                Some(kind) if REFS.contains(&kind) => mention.push(Value::Object(object([
                    ("kind", text(kind)),
                    ("target", held(i, "target")),
                    ("gone", held(i, "gone")),
                    ("text", held(i, "text")),
                ]))),
                _ => {}
            }
        }
        let rows = object([
            ("questions", Value::Array(questions)),
            ("notes", Value::Array(notes)),
            ("mention", Value::Array(mention)),
        ]);
        Ok(Printed {
            rows: Value::Object(rows),
            left_out,
        })
    }
}

/// A test's results in words by day: the newest a report flags, else the newest
fn words_days<'a>(
    name: &'a str,
    said: &'a [Word],
    moved: &HashMap<(&'a str, String), &'a Value>,
) -> Days<'a, Word> {
    let newest = said.iter().rev();
    let flagged = newest.clone().filter(|w| !w.flag.is_empty());
    Days::of(
        flagged.chain(newest),
        |w| &w.written,
        |w| moved.get(&(name, py_str(&w.at))).copied(),
    )
}

/// What a prep holds already, as its references name it
#[derive(Default)]
struct Have {
    journal: HashSet<i64>,
    followups: HashSet<i64>,
    /// A result by its test, unit, day and whether it is in words
    results: HashSet<(String, String, Option<String>, bool)>,
}

impl Have {
    fn add(&mut self, body: &Map) {
        let reference = body.get("ref");
        match as_str(body.get("kind")) {
            Some("journal") => self.journal.extend(id_of(reference)),
            Some("followup") => self.followups.extend(id_of(reference)),
            Some("result") => {
                let Some(r) = as_object(reference) else {
                    return;
                };
                let (Some(name), Some(unit)) = (as_str(r.get("name")), as_str(r.get("unit")))
                else {
                    return;
                };
                let day = match r.get("d") {
                    None | Some(Value::Null) => None,
                    Some(Value::Str(d)) => Some(d.clone()),
                    Some(_) => return,
                };
                let words = r.get("words") == Some(&Value::Bool(true));
                self.results
                    .insert((name.to_owned(), unit.to_owned(), day, words));
            }
            _ => {}
        }
    }

    /// Whether it holds the result of this day, or of the day it was imported with (`was`)
    fn result(&self, name: &str, unit: &str, day: &str, was: Option<&Value>, words: bool) -> bool {
        let holds = |day: Option<&str>| {
            let key = (
                name.to_owned(),
                unit.to_owned(),
                day.map(str::to_owned),
                words,
            );
            self.results.contains(&key)
        };
        holds(Some(day))
            || match was {
                None | Some(Value::Null) => holds(None),
                Some(Value::Str(was)) => holds(Some(was)),
                Some(_) => false,
            }
    }
}

enum Listed<'a> {
    Number(&'a Point),
    Words(&'a Word),
}

/// A result that may be pulled in
struct Found<'a> {
    name: &'a str,
    unit: &'a str,
    /// The day as written, which a reference keeps, and the day it was for the reader
    day: &'a String,
    on: &'a String,
    at: &'a Value,
    result: Listed<'a>,
}

impl Found<'_> {
    fn flagged(&self) -> bool {
        match self.result {
            Listed::Number(p) => p.out_of_range().is_some(),
            Listed::Words(w) => !w.flag.is_empty(),
        }
    }
}

/// What an export holds of the visit prep as `reader` sees it: every prep with its shared items, the general one first
/// where it has any, and the reader's own "Only me" items apart, by their prep's appointment. With no reader, the shared
/// ones alone.
pub fn for_export(rows: &Rows, reader: Option<i64>) -> Answer<(Vec<Value>, Vec<Value>)> {
    const EXPORTED: [&str; 12] = [
        "id",
        "kind",
        "text",
        "ref",
        "state",
        "answer",
        "followup",
        "carried_from",
        "by",
        "at",
        "changed",
        "changed_by",
    ];
    let user = reader.unwrap_or(crate::snapshot::rows::UNKNOWN);
    // the rev isn't exported
    let rev = |_: Table, _: i64| String::new();
    let exported = |item: Map| {
        let mut out = Map::new();
        for key in EXPORTED {
            out.insert(key, held(&item, key));
        }
        Value::Object(out)
    };
    let mut shared: HashMap<Option<i64>, Vec<Value>> = HashMap::new();
    let mut own: IndexMap<Option<i64>, Vec<Value>> = IndexMap::new();
    for row in visible(rows, reader) {
        match &row.body {
            Value::Str(words) if row.prep_id.is_none() && row.private_to.is_some() => {
                let lines = draft(row, words, user, &rev).into_iter();
                own.entry(None).or_default().extend(lines.map(exported));
            }
            Value::Object(body) => {
                let one = exported(item(row, body, user, &rev));
                match row.private_to {
                    Some(_) => own.entry(row.prep_id).or_default().push(one),
                    None => shared.entry(row.prep_id).or_default().push(one),
                }
            }
            _ => {}
        }
    }
    let mut out = Vec::new();
    let mut idents: HashMap<Option<i64>, Value> = HashMap::from([(None, Value::Null)]);
    if let Some(items) = shared.remove(&None) {
        let general = object([("appt", Value::Null), ("items", Value::Array(items))]);
        out.push(Value::Object(general));
    }
    let none = Map::new();
    for (row, body) in preps(rows) {
        let kept = as_object(body.get("appt")).unwrap_or(&none);
        idents.insert(Some(row.id), held(kept, "ident"));
        let mut appt = Map::new();
        for key in ["ident", "t", "title", "who", "where"] {
            appt.insert(key, held(kept, key));
        }
        let visit = as_object(body.get("visit")).filter(|v| !v.is_empty());
        let visit = visit.map_or(Value::Null, |v| {
            Value::Object(object([("t", held(v, "t")), ("title", held(v, "title"))]))
        });
        let items = shared.remove(&Some(row.id)).unwrap_or_default();
        out.push(Value::Object(object([
            ("appt", Value::Object(appt)),
            ("visit", visit),
            ("done", Value::Bool(body.get("done").is_some_and(truthy))),
            ("done_at", held(body, "done_at")),
            ("by", text(&*row.created_name)),
            ("at", int(row.created)),
            ("changed", row.changed.map_or(Value::Null, int)),
            (
                "changed_by",
                row.changed_name.as_deref().map_or(Value::Null, text),
            ),
            ("items", Value::Array(items)),
        ])));
    }
    let mut mine: Vec<(Value, Vec<Value>)> = own
        .into_iter()
        .filter_map(|(prep, items)| Some((idents.get(&prep)?.clone(), items)))
        .collect();
    mine.sort_by_key(|(ident, _)| *ident != Value::Null);
    let group = |(ident, items)| {
        Value::Object(object([
            ("appt_ident", ident),
            ("items", Value::Array(items)),
        ]))
    };
    let left_out =
        prep_damage(rows, reader).saturating_add(unread(rows, PREPS, &["id", "profile_id"]));
    Answer {
        body: (out, mine.into_iter().map(group).collect()),
        left_out,
    }
}

/// Whether a new item of the person's is "Only me" unless they say otherwise: a viewer's is, and anyone else's is as
/// their newest one is. Where an item's marks can't be read, it is.
pub fn only_me(rows: &Rows, user: i64, role: &str) -> bool {
    if role == "viewer" || unread(rows, ITEMS, &ITEM_MARKS) > 0 {
        return true;
    }
    let seen = visible(rows, Some(user)).into_iter();
    // the writer's mark may be the one that couldn't be read: whom it is "Only me" for says it too
    let theirs = seen.filter(|r| r.created_by == Some(user) || r.private_to == Some(user));
    let newest = theirs.max_by_key(|r| r.id);
    newest.is_some_and(|r| r.private_to.is_some())
}

/// How many of the profile's items the person sees
pub fn count_items(rows: &Rows, reader: i64) -> usize {
    visible(rows, Some(reader)).len()
}

/// A reference item of [`Prep::print_rows`] as one line; `day` writes a day
pub fn ref_line(item: &Value, day: &dyn Fn(&str) -> String) -> String {
    let none = Map::new();
    let item = as_object(Some(item)).unwrap_or(&none);
    let kind = as_str(item.get("kind")).unwrap_or_default();
    let word = match kind {
        "journal" => "Journal",
        "result" => "Result",
        "followup" => "Follow-up",
        _ => "Record",
    };
    let Some(t) = as_object(item.get("target")).filter(|t| !t.is_empty()) else {
        let gone = item.get("gone").filter(|g| truthy(g));
        let gone = gone.map_or_else(|| GONE.to_owned(), py_str);
        return format!("{word} · {gone}");
    };
    let given = |key: &str| t.get(key).filter(|v| truthy(v)).map(py_str);
    let dated = |key: &str| given(key).map(|d| day(&d));
    let mut parts = vec![Some(word.to_owned())];
    match kind {
        "journal" => {
            parts.push(dated("t"));
            let severity = t.get("severity").filter(|s| **s != Value::Null);
            let severity =
                severity.map_or_else(String::new, |s| format!(" (severity {})", py_str(s)));
            parts.push(Some(given("title").unwrap_or_default() + &severity));
        }
        "result" => {
            parts.push(given("d").map(|d| {
                let shown = day(&given("on").unwrap_or(d));
                let ahead = t.get("ahead").is_some_and(truthy);
                let ahead = if ahead { ", dated ahead of today" } else { "" };
                shown + ahead
            }));
            let named: Vec<String> = ["name", "value", "unit"]
                .into_iter()
                .filter_map(given)
                .collect();
            parts.push(Some(named.join(" ")));
            parts.push(given("flag"));
            parts.push(given("range").map(|range| format!("range {range}")));
        }
        _ => {
            parts.push(given("text"));
            parts.push(dated("due").map(|due| format!("by {due}")));
            parts.push(given("done").map(|_| "done".to_owned()));
        }
    }
    let parts: Vec<String> = parts
        .into_iter()
        .flatten()
        .filter(|p| !p.is_empty())
        .collect();
    parts.join(" · ")
}
