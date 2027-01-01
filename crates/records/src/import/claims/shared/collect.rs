//! The claims of a read: rows found in several files counted once, source keys, and the events, details and costs made
//! of them

use std::collections::{BTreeSet, HashMap, HashSet};

use pycompat::json::{Object, Value, py_str};
use pycompat::text::{first, join_words, lower, strip, title};

use crate::import::{Budget, Stop, Warning};
use crate::keys::source::FirstUnused;
use crate::labs::row::block;

use super::status::{Amount, TakenBack, ZERO, amount_of, owed};
use super::values::{int, number, object, text, weight};
use super::{is_facility, negatives, says_denied, stage, sum, truthy, voided};

/// What a claim's row says, as far as counting it once goes
pub struct Row {
    /// The day, or the instant
    pub t: String,
    pub status: Value,
    pub billed: Option<f64>,
    pub paid: Option<f64>,
    pub owe: Option<f64>,
    /// What tells the lines of one claim apart, "" where the file says nothing
    pub desc: String,
    pub code: String,
    /// The file says apart that the claim was denied
    pub denied: bool,
    /// The row's values written as Python writes a list of them: of files that tie, the greater is kept. Of a CSV
    /// export's row this is the whole row, with what it `was`.
    pub written: String,
}

/// What a claim's row holds beside its place in a list, with its number or id
pub(in crate::import::claims) fn row_bytes(number: &str, row: &Row) -> usize {
    let texts = [number, &row.t, &row.desc, &row.code, &row.written];
    texts
        .iter()
        .map(|t| block(t.len()))
        .fold(weight(&row.status), usize::saturating_add)
}

/// A Costs row
pub struct Cost<'a> {
    pub id: i64,
    pub date: &'a str,
    pub insurer: &'a str,
    pub billed: Option<f64>,
    pub paid: Option<f64>,
    pub owe: Option<f64>,
    pub status: &'a Value,
    pub kind: &'a str,
    pub category: &'a str,
    pub provider: &'a str,
    pub title: &'a Value,
    /// The part toward the deductible, where the file gives one
    pub ded: Option<f64>,
}

/// An event and its detail
pub struct Entry<'a> {
    pub t: String,
    pub kind: &'a str,
    pub title: Value,
    pub sub: String,
    pub detail: Vec<(&'static str, Value)>,
    pub key: String,
    /// When it ends, where later than `t`
    pub end: Option<String>,
    /// More of the event; a null, an empty text and an empty list are left out
    pub extra: Vec<(&'static str, Value)>,
}

fn plural(n: u64) -> &'static str {
    if n == 1 { "" } else { "s" }
}

/// The note that voided claims are counted as $0
pub fn voided_as_zero(n: u64) -> Warning {
    let (s, are) = (plural(n), if n == 1 { "is" } else { "are" });
    Warning::Plain(format!(
        "{n} claim{s} the insurer marked voided or cancelled {are} counted as $0."
    ))
}

/// The note on amounts too large to be one
pub fn too_large_left_out(n: u64) -> Warning {
    let (s, are) = (plural(n), if n == 1 { "it is" } else { "they are" });
    Warning::Plain(format!(
        "Left out {n} amount{s} too large to be one (over $1,000,000,000,000): {are} shown as not given."
    ))
}

/// The warning for currencies that aren't dollars
pub fn currency_said(codes: &BTreeSet<String>) -> Option<Warning> {
    let others: Vec<&str> = codes
        .iter()
        .map(String::as_str)
        .filter(|c| *c != "USD" && c.len() == 3 && c.bytes().all(|b| b.is_ascii_uppercase()))
        .take(5)
        .collect();
    let (last, before) = others.split_last()?;
    let and = if before.is_empty() { "" } else { " and " };
    Some(Warning::Check(format!(
        "Some amounts are in {}{and}{last}. Costs converts no currency: it keeps each number as written and shows it \
         in dollars.",
        before.join(", ")
    )))
}

/// A line of a claim, by its number among the day-and-words, with amounts
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Found {
    Amounts(usize, Amount, Amount),
    At(usize, Amount),
}

/// What an event and its detail take beside their values: their places in the list of events and the map of details,
/// which have spare room, and the detail's id
const EVENT_SPOTS: usize = 2 * size_of::<(String, Value)>() + 2 * 96 + 32;

/// As [`EVENT_SPOTS`], for a Costs row
const COST_SPOT: usize = 2 * size_of::<Value>();

/// A source key in the set of those used, beside its text
const KEY_BYTES: usize = 64;

/// What [`Claims::settled`] builds for a row, beside its words: its place in every table, set and list
const SETTLED_BYTES: usize = 1200;

/// As [`SETTLED_BYTES`], more for a voided row: what it voids and what it is found by
const VOIDED_BYTES: usize = 800;

/// What [`Claims::latest`] builds for a row: its place among the rows and in its claim number's group
const LATEST_BYTES: usize = 200;

/// A row that takes amounts back, as [`Claims::over`] keeps it
pub(in crate::import::claims) const TAKEN_BACK_BYTES: usize = 200;

/// A row as [`Claims::settled`] compares it
struct Seen<'a> {
    file: &'a str,
    row: &'a Row,
    line: usize,
    stage: u8,
}

impl Seen<'_> {
    fn at(&self, whole: bool) -> Found {
        let billed = if whole {
            ZERO
        } else {
            amount_of(self.row.billed)
        };
        Found::At(self.line, billed)
    }

    fn by_void(&self) -> [Found; 4] {
        let (billed, owe) = (amount_of(self.row.billed), amount_of(self.row.owe));
        [(billed, owe), (billed, ZERO), (ZERO, owe), (ZERO, ZERO)]
            .map(|(b, o)| Found::Amounts(self.line, b, o))
    }

    /// What a voided row is found by: its line and amounts, or for a pending row its line and amount billed
    fn voids(&self, whole: bool) -> [Found; 3] {
        let (billed, owe) = (amount_of(self.row.billed), amount_of(self.row.owe));
        [
            Found::Amounts(self.line, billed, owe),
            self.at(whole),
            Found::At(self.line, ZERO),
        ]
    }

    /// What a void would find this row by, where it can be voided
    fn taken_by(&self, whole: bool) -> impl Iterator<Item = Found> {
        let open = owed(self.row.billed, self.row.owe) && self.stage < 2;
        let pending = (self.stage == 0).then(|| self.at(whole));
        let found = open.then(|| self.by_void().into_iter().chain(pending));
        found.into_iter().flatten()
    }

    /// The amounts two files' rows of one line are told apart by
    fn amounts(&self) -> (Amount, Amount, Amount, bool) {
        (
            amount_of(self.row.billed),
            amount_of(self.row.paid),
            amount_of(self.row.owe),
            self.row.denied || says_denied(&self.row.status),
        )
    }
}

fn counted(rows: &[Seen<'_>], of: &[usize]) -> HashMap<(Amount, Amount, Amount, bool), usize> {
    let mut found = HashMap::new();
    for row in of.iter().filter_map(|&at| rows.get(at)) {
        *found.entry(row.amounts()).or_insert(0) += 1;
    }
    found
}

/// The rows of one stage of one line, by the file, each file in the order first met
#[derive(Default)]
struct Given<'a> {
    stage: u8,
    files: Vec<(&'a str, Vec<usize>)>,
    place: HashMap<&'a str, usize>,
}

/// Collects the events, details and costs of a read's claims
#[derive(Default)]
pub struct Claims {
    /// Claims and rows left out as listed twice, claims counted as $0, and amounts that couldn't be read
    pub repeated: u64,
    pub voided: u64,
    pub unread: u64,
    pub warnings: Vec<Warning>,
    name: &'static str,
    unit: (&'static str, &'static str),
    events: Vec<(String, Value)>,
    details: Object,
    costs: Vec<Value>,
    keys: FirstUnused,
    back: TakenBack,
    newest: HashMap<String, String>,
    again: u64,
    pending: u64,
    partial: u64,
    differ: u64,
    mixed: u64,
    too_large: u64,
}

impl Claims {
    /// `unit`: what one row of a claim number's is called, and several
    pub fn new(name: &'static str, unit: (&'static str, &'static str)) -> Claims {
        Claims {
            name,
            unit,
            ..Claims::default()
        }
    }

    /// The importer whose claims these are
    pub fn name(&self) -> &'static str {
        self.name
    }

    /// Every (file, row) of the upload, before [`Claims::settled`] is asked of one claim number's
    pub fn over(&mut self, rows: &[(&str, &Row)]) {
        self.back = negatives(rows.iter().map(|(_, r)| (first(&r.t, 10), r.billed, r.owe)));
        for (file, row) in rows {
            let newest = self.newest.entry((*file).to_owned()).or_default();
            if row.t > *newest {
                newest.clone_from(&row.t);
            }
        }
    }

    /// Whether a row counts as $0
    pub fn dead(&self, status: &Value, day: &str, billed: Option<f64>, owe: Option<f64>) -> bool {
        voided(status, first(day, 10), billed, owe, &self.back)
    }

    fn row_dead(&self, row: &Row) -> bool {
        self.dead(&row.status, &row.t, row.billed, row.owe)
    }

    /// Which rows of one claim number count, of those of every file of an upload, in the order given. `whole`: a row is a
    /// whole claim, told by its day; else a line is a day, words, code and amount billed. No file's name nor the order
    /// of the rows matters, but between files that say the same:
    ///
    /// 1. A line several files give at one stage counts once: the rows of one file, first one that has it voided and live
    ///    again, then by how often it has the line, how late its claims go, and the higher share.
    /// 2. A voided row takes out the one another file has it as before, and a pending row gives way to its line's decided
    ///    or voided one.
    /// 3. A voided row beside others that count is left out; alone it is kept, for the caller to count as $0.
    pub fn settled(
        &mut self,
        came: &[(&str, &Row)],
        whole: bool,
        b: &mut Budget,
    ) -> Result<Vec<usize>, Stop> {
        b.cells(came.len().saturating_mul(8))?;
        let held = b.held();
        for (_, row) in came {
            let voided = if stage(&row.status) == 2 {
                VOIDED_BYTES
            } else {
                0
            };
            let words = block(row.desc.len()) + block(row.code.len());
            b.hold(SETTLED_BYTES + voided + words)?;
        }
        let says = |part: fn(&Row) -> &String| came.iter().all(|(_, r)| !part(r).is_empty());
        let (says_desc, says_code) = (says(|r| &r.desc), says(|r| &r.code));
        let words = |said: bool, s: &str| {
            if said {
                lower(&join_words(s))
            } else {
                String::new()
            }
        };
        let mut lines: HashMap<(&str, String, String), usize> = HashMap::new();
        let rows: Vec<Seen> = came
            .iter()
            .map(|&(file, row)| {
                let next = lines.len();
                let line = (
                    row.t.as_str(),
                    words(says_desc, &row.desc),
                    words(says_code, &row.code),
                );
                Seen {
                    file,
                    row,
                    line: *lines.entry(line).or_insert(next),
                    stage: stage(&row.status),
                }
            })
            .collect();

        let gone: HashSet<(&str, Found)> = rows
            .iter()
            .filter(|r| r.stage == 2)
            .flat_map(|r| r.voids(whole).map(|k| (r.file, k)))
            .collect();
        let every: HashSet<Found> = gone.iter().map(|(_, k)| *k).collect();
        // live again in the file that voids it
        let resent: HashSet<Found> = rows
            .iter()
            .filter(|r| r.taken_by(whole).any(|k| gone.contains(&(r.file, k))))
            .flat_map(|r| r.taken_by(whole))
            .collect();
        // 2: voided and live again in this file; 1: voided by no file; 0: voided by another
        let stands = |file: &str, of: &[usize]| -> u8 {
            let keys = || {
                of.iter()
                    .filter_map(|&at| rows.get(at))
                    .flat_map(|r| r.taken_by(whole))
            };
            if keys().any(|k| gone.contains(&(file, k))) {
                2
            } else {
                u8::from(!keys().any(|k| every.contains(&k)))
            }
        };

        let mut groups: Vec<Given> = Vec::new();
        let mut group_of: HashMap<(u8, Found), usize> = HashMap::new();
        for (at, r) in rows.iter().enumerate() {
            let next = groups.len();
            let g = *group_of.entry((r.stage, r.at(whole))).or_insert(next);
            if g == next {
                groups.push(Given {
                    stage: r.stage,
                    ..Given::default()
                });
            }
            let Some(group) = groups.get_mut(g) else {
                continue;
            };
            let next = group.files.len();
            let f = *group.place.entry(r.file).or_insert(next);
            if f == next {
                group.files.push((r.file, Vec::new()));
            }
            if let Some((_, of)) = group.files.get_mut(f) {
                of.push(at);
            }
        }

        let mut kept: Vec<(usize, usize)> = Vec::new(); // (group, row)
        let mut differ = false;
        for (g, group) in groups.iter().enumerate() {
            let rank = |(file, of): &(&str, Vec<usize>)| {
                let each = || of.iter().filter_map(|&at| rows.get(at));
                let mut written: Vec<&str> = each().map(|r| r.row.written.as_str()).collect();
                written.sort_unstable();
                (
                    stands(file, of),
                    of.len(),
                    self.newest.get(*file).map_or("", String::as_str),
                    sum(each().map(|r| r.row.owe.unwrap_or_default())),
                    written,
                )
            };
            // the first of the greatest
            let mut files = group.files.iter().enumerate();
            let Some((mut best, one)) = files.next() else {
                continue;
            };
            if group.files.len() > 1 {
                let mut most = rank(one);
                for (f, one) in files {
                    let this = rank(one);
                    if this.partial_cmp(&most) == Some(std::cmp::Ordering::Greater) {
                        (best, most) = (f, this);
                    }
                }
            }
            let Some((_, best_rows)) = group.files.get(best) else {
                continue;
            };
            let held = counted(&rows, best_rows);
            for (f, (file, of)) in group.files.iter().enumerate() {
                if f == best {
                    continue;
                }
                if counted(&rows, of)
                    .iter()
                    .all(|(k, n)| held.get(k).is_some_and(|most| n <= most))
                {
                    self.again += u64::try_from(of.len()).unwrap_or(u64::MAX);
                } else {
                    differ = differ || (group.stage < 2 && stands(file, of) > 0);
                }
            }
            kept.extend(best_rows.iter().map(|&at| (g, at)));
        }

        let stage_of = |g: usize| groups.get(g).map_or(1, |g| g.stage);
        let voided_rows: Vec<&Seen> = kept
            .iter()
            .filter(|(g, _)| stage_of(*g) == 2)
            .filter_map(|&(_, at)| rows.get(at))
            .filter(|r| !r.voids(whole).iter().any(|k| resent.contains(k)))
            .collect();
        let mut takes: HashMap<Found, usize> = HashMap::new();
        for r in &voided_rows {
            let (billed, owe) = (amount_of(r.row.billed), amount_of(r.row.owe));
            *takes
                .entry(Found::Amounts(r.line, billed, owe))
                .or_insert(0) += 1;
        }
        let mut later: HashSet<Found> = voided_rows.iter().flat_map(|r| r.voids(whole)).collect();
        for &(g, at) in &kept {
            let Some(r) = rows.get(at) else { continue };
            if stage_of(g) == 1 && owed(r.row.billed, r.row.owe) {
                later.insert(r.at(whole));
                later.insert(Found::At(r.line, ZERO));
            }
        }
        let mut rest = Vec::new();
        for (g, at) in kept {
            let Some(r) = rows.get(at) else { continue };
            let how = stage_of(g);
            let void = (how == 1 && owed(r.row.billed, r.row.owe))
                .then(|| {
                    r.by_void()
                        .into_iter()
                        .find(|k| takes.get(k).is_some_and(|&n| n > 0))
                })
                .flatten();
            if let Some(void) = void {
                if let Some(n) = takes.get_mut(&void) {
                    *n -= 1;
                }
            } else if how == 0 && r.taken_by(whole).any(|k| later.contains(&k)) {
                self.pending += 1;
            } else {
                rest.push((g, at));
            }
        }
        let live: Vec<(usize, usize)> = rest
            .iter()
            .copied()
            .filter(|&(_, at)| rows.get(at).is_some_and(|r| !self.row_dead(r.row)))
            .collect();
        if !live.is_empty() {
            self.partial += u64::try_from(rest.len() - live.len()).unwrap_or_default();
            rest = live;
        }
        self.differ += u64::from(differ);

        // whether no file has every one of the lines kept; each line's files are looked at once
        let mut looked = HashSet::new();
        let mut shared: Option<Vec<&str>> = None;
        for &(g, _) in &rest {
            let Some(group) = groups.get(g).filter(|_| looked.insert(g)) else {
                continue;
            };
            match &mut shared {
                None => shared = Some(group.files.iter().map(|(file, _)| *file).collect()),
                Some(shared) => shared.retain(|file| group.place.contains_key(file)),
            }
        }
        self.mixed += u64::from(shared.is_some_and(|files| files.is_empty()));

        let mut order: Vec<usize> = rest.into_iter().map(|(_, at)| at).collect();
        order.sort_unstable();
        b.give_back(held);
        Ok(order)
    }

    /// Which of an insurer's own claims count, by (file, claim number, row) of each, in the order given
    pub fn latest(
        &mut self,
        came: &[(&str, String, Row)],
        b: &mut Budget,
    ) -> Result<Vec<usize>, Stop> {
        for (_, _, row) in came {
            let negative = |x: Option<f64>| x.unwrap_or_default() < 0.0;
            if negative(row.billed) || negative(row.owe) {
                b.hold(TAKEN_BACK_BYTES)?;
            }
        }
        let held = b.held();
        b.hold(came.len().saturating_mul(LATEST_BYTES))?;
        let rows: Vec<(&str, &Row)> = came.iter().map(|(file, _, row)| (*file, row)).collect();
        self.over(&rows);
        let mut groups: Vec<Vec<usize>> = Vec::new();
        let mut group_of: HashMap<(&str, &str), usize> = HashMap::new();
        for (at, (_, claim, row)) in came.iter().enumerate() {
            let next = groups.len();
            let g = *group_of
                .entry((claim.as_str(), row.t.as_str()))
                .or_insert(next);
            if g == next {
                groups.push(Vec::new());
            }
            if let Some(group) = groups.get_mut(g) {
                group.push(at);
            }
        }
        let mut kept = Vec::new();
        for group in groups {
            let one: Vec<(&str, &Row)> = group
                .iter()
                .filter_map(|&at| rows.get(at).copied())
                .collect();
            let settled = self.settled(&one, true, b)?;
            kept.extend(settled.into_iter().filter_map(|at| group.get(at).copied()));
        }
        kept.sort_unstable();
        b.give_back(held);
        Ok(kept)
    }

    /// The first candidate key not used yet; none, and counted, where every one is taken
    pub fn key(&mut self, candidates: &[Option<String>]) -> Option<String> {
        let key = self.keys.take(candidates);
        self.repeated += u64::from(key.is_none());
        key
    }

    /// An event with its detail, and its id. The detail is given the day, provider and facility a visit would be found
    /// by.
    pub fn add(&mut self, entry: Entry<'_>, b: &mut Budget) -> Result<i64, Stop> {
        let id = i64::try_from(self.events.len()).unwrap_or(i64::MAX - 1) + 1;
        let Entry {
            t,
            kind,
            title,
            sub,
            detail,
            key,
            end,
            extra,
        } = entry;
        b.hold(block(key.len()) + KEY_BYTES)?;
        let day = first(&t, 10);
        let given = |key: &str| {
            let found = detail.iter().find(|(k, _)| *k == key).map(|(_, v)| v);
            found.filter(|v| truthy(v))
        };
        let mut visit = vec![("date", text(day))];
        if let Some(end) = given("end") {
            let end = py_str(end);
            if first(&end, 10) != day {
                visit.push(("end", text(first(&end, 10))));
            }
        }
        if let Some(provider) = given("provider") {
            visit.push(("provider", provider.clone()));
        }
        if kind == "claim"
            && let Some(Value::Array(lines)) = given("lines")
            && is_facility(lines)?
        {
            visit.push(("facility", Value::Bool(true)));
        }
        let mut detail = detail;
        detail.push(("visit", Value::Object(object(visit))));

        let mut event = vec![
            ("id", int(id)),
            ("t", text(&t)),
            ("k", text(kind)),
            ("title", title),
            ("sub", Value::Str(sub)),
        ];
        if let Some(end) = end.filter(|e| !e.is_empty()) {
            event.push(("end", Value::Str(end)));
        }
        event.extend(extra.into_iter().filter(|(_, v)| match v {
            Value::Null => false,
            Value::Str(s) => !s.is_empty(),
            Value::Array(items) => !items.is_empty(),
            _ => true,
        }));
        event.push(("key", Value::Str(key)));
        let event = Value::Object(object(event));
        let detail = Value::Object(object(detail));
        let values = weight(&event).saturating_add(weight(&detail));
        b.answer(values.saturating_add(block(t.len()) + EVENT_SPOTS))?;
        self.details.insert(id.to_string(), detail);
        self.events.push((t, event));
        Ok(id)
    }

    /// A Costs row
    pub fn cost(&mut self, cost: Cost<'_>, b: &mut Budget) -> Result<(), Stop> {
        self.too_large += [cost.billed, cost.paid, cost.owe]
            .iter()
            .map(|x| u64::from(x.is_none()))
            .sum::<u64>();
        let mut row = vec![
            ("id", int(cost.id)),
            ("d", text(first(cost.date, 10))),
            ("ins", text(cost.insurer)),
            ("billed", number(cost.billed)),
            ("paid", number(cost.paid)),
            ("owe", number(cost.owe)),
            ("status", cost.status.clone()),
            ("kind", text(cost.kind)),
            ("cat", text(cost.category)),
            ("prov", Value::Str(title(strip(cost.provider)))),
            ("title", cost.title.clone()),
        ];
        if let Some(ded) = cost.ded {
            row.push(("ded", Value::Float(ded)));
        }
        let row = Value::Object(object(row));
        b.answer(weight(&row).saturating_add(COST_SPOT))?;
        self.costs.push(row);
        Ok(())
    }

    /// Whether no claim was added
    pub fn is_empty(&self) -> bool {
        self.events.is_empty()
    }

    /// What was left out or couldn't be settled, and the claims counted as $0, as warnings
    pub fn left_out(&self) -> Vec<Warning> {
        let rows = |n: u64, what: &str| {
            let unit = if n == 1 { self.unit.0 } else { self.unit.1 };
            format!("{n} {what}{unit}")
        };
        let mut out = Vec::new();
        if self.voided > 0 {
            out.push(voided_as_zero(self.voided));
        }
        if self.partial > 0 {
            let (of, its) = if self.partial == 1 {
                ("a claim that has", "its")
            } else {
                ("claims that have", "their")
            };
            out.push(Warning::Check(format!(
                "Left out {} of {of} others: check {its} amounts.",
                rows(self.partial, "voided ")
            )));
        }
        if self.pending > 0 {
            out.push(Warning::Plain(format!(
                "Left out {} that this upload also has as processed or voided.",
                rows(self.pending, "pending ")
            )));
        }
        if self.again > 0 {
            out.push(Warning::Plain(format!(
                "Left out {} that another file of this upload has too.",
                rows(self.again, "")
            )));
        }
        let numbers = |n: u64| {
            if n == 1 {
                format!("{n} claim number has")
            } else {
                format!("{n} claim numbers have")
            }
        };
        if self.mixed > 0 {
            out.push(Warning::Check(format!(
                "{} different rows in two files of this upload, and they were added up as lines of one claim. Check the \
                 amounts if one file corrects the other.",
                numbers(self.mixed)
            )));
        }
        if self.differ > 0 {
            out.push(Warning::Check(format!(
                "{} other amounts in another file of this upload. Those kept are from the file with the latest claims, \
                 or the higher share where the files don't tell. Check them.",
                numbers(self.differ)
            )));
        }
        out
    }

    /// The data, its events by time, and every warning. `no_date` claims had no service date.
    pub fn result(mut self, no_date: u64) -> (Value, Vec<Warning>) {
        let mut warnings = std::mem::take(&mut self.warnings);
        if self.too_large > 0 {
            warnings.push(too_large_left_out(self.too_large));
        }
        if self.unread > 0 {
            let (s, count) = if self.unread == 1 {
                ("", "it counts")
            } else {
                ("s", "they count")
            };
            warnings.push(Warning::Check(format!(
                "{} amount{s} in the file couldn't be read, so {count} as $0.",
                self.unread
            )));
        }
        warnings.extend(self.left_out());
        let were = |n: u64| if n == 1 { "was" } else { "were" };
        if no_date > 0 {
            warnings.push(Warning::Plain(format!(
                "{no_date} claim{} had no service date and {} left out.",
                plural(no_date),
                were(no_date)
            )));
        }
        if self.repeated > 0 {
            warnings.push(Warning::Plain(format!(
                "{} claim{} appeared twice (same claim number and date) and {} left out.",
                self.repeated,
                plural(self.repeated),
                were(self.repeated)
            )));
        }
        self.events.sort_by(|a, b| a.0.cmp(&b.0));
        let events = self.events.into_iter().map(|(_, e)| e).collect();
        let data = object([
            ("events", Value::Array(events)),
            ("details", Value::Object(self.details)),
            ("labs", Value::Array(Vec::new())),
            ("costs", Value::Array(self.costs)),
        ]);
        (Value::Object(data), warnings)
    }
}
