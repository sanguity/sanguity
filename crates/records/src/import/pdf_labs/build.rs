//! The records of the reports read (0.4.2's `_build`): a document for each file, a hidden labitem for each panel or
//! lone test, an event for each collection day, and a series for each test.
//!
//! Rows are grouped in one pass each over maps that keep their order, so the work grows with the rows.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::Arc;

use indexmap::IndexMap;
use pycompat::json::{Int, Key, Object, Value};
use pycompat::repr::repr;
use pycompat::text::{first, lower, strip};

use super::layout::{Layout, is_number};
use super::report::Found;
use crate::import::ccda::heap;
use crate::import::clinical::lab_day_title;
use crate::import::{Budget, Data, RESULT_BYTES, Stop, Warning};
use crate::keys::source::{
    Field, hash_a, name_unit_series, pdf_labday_id, pdf_loinc_series, pdf_repeat_id, pdf_result_id,
};
use crate::labs::build::day_sub;
use crate::labs::names::LabNames;
use crate::labs::number::{DecimalComma, Number, comparator, whole};
use crate::labs::ranges::{Bounds, kept_flag, range_part, range_text};
use crate::labs::row::block;

const NAME: &str = "pdf-labs";
/// Things one warning names
const NAMED: usize = 5;

/// A report that gave results
pub(in crate::import) struct Kept {
    pub rel: String,
    pub lay: &'static dyn Layout,
    /// Its document's key
    pub key: String,
    pub provider: Arc<str>,
    pub specimen: Arc<str>,
    pub results: Vec<Found>,
}

/// A result with its report and what its value and range read as
struct Row<'a> {
    found: &'a Found,
    /// The place of its report
    of: usize,
    rep: &'a Kept,
    x: Option<Number>,
    bounds: Bounds,
    flag: String,
}

impl Row<'_> {
    /// The specimen's number as its own report's header had it
    fn specimen(&self) -> &str {
        &self.found.own.specimen
    }
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn number(x: Option<Number>) -> Value {
    match x {
        None => Value::Null,
        Some(x) if x.whole => whole(x.value),
        Some(x) => Value::Float(x.value),
    }
}

fn object(fields: Vec<(&'static str, Value)>) -> Value {
    Value::Object(fields.into_iter().map(|(k, v)| (Key::from(k), v)).collect())
}

fn or_null(s: &str) -> Value {
    if s.is_empty() { Value::Null } else { text(s) }
}

#[derive(Default)]
struct Events {
    /// For a scanned read: what each lab detail says of the document it was read from
    scan: Option<Value>,
    /// Each with its time and id, to be put in order
    events: Vec<(String, usize, Value)>,
    details: Object,
}

impl Events {
    /// Adds an event and gives its id. What `extra` holds of nothing is left out.
    fn add(
        &mut self,
        [t, kind, title, sub]: [&str; 4],
        detail: Value,
        extra: Vec<(&'static str, Value)>,
        b: &mut Budget,
    ) -> Result<usize, Stop> {
        let id = self.events.len() + 1;
        let mut fields = vec![
            ("id", count(id)),
            ("t", text(t)),
            ("k", text(kind)),
            ("title", text(title)),
            ("sub", text(sub)),
        ];
        fields.extend(extra.into_iter().filter(|(_, value)| match value {
            Value::Null => false,
            Value::Str(s) => !s.is_empty(),
            Value::Int(Int::Small(n)) => *n != 0,
            _ => true,
        }));
        let mut detail = detail;
        if let (Some(scan), Value::Object(fields)) = (&self.scan, &mut detail) {
            fields.insert("scan", scan.clone());
        }
        let event = object(fields);
        b.hold(heap(&event) + heap(&detail) + block(t.len()) + RESULT_BYTES)?;
        self.events.push((t.to_owned(), id, event));
        self.details.insert(Key::from(id.to_string()), detail);
        Ok(id)
    }
}

/// When, cut to the minute; a date alone where the time is the noon a date is given
pub(in crate::import) fn display(t: &str) -> String {
    if t.len() == 19 && t.get(10..) == Some("T12:00:00") {
        first(t, 10).to_owned()
    } else {
        first(t, 16).replace('T', " ")
    }
}

fn unit_key(unit: &str) -> String {
    lower(strip(unit)).replace(' ', "").replace(['µ', 'μ'], "u")
}

/// ", " between the first few of `n` things, and how many more there are
fn some_of(shown: Vec<String>, n: usize) -> String {
    let more = n.saturating_sub(NAMED);
    let mut out = shown.join(", ");
    if more > 0 {
        out.push_str(&format!(" and {more} more"));
    }
    out
}

/// The results of one collection, by panel and test, each with its place
type Tests<'a> = IndexMap<[String; 2], Vec<(usize, usize, &'a Found)>>;

/// The results that a later report of the same specimen gives another value, each with the one that replaces it
fn superseded<'a>(
    reports: &'a [Kept],
    b: &mut Budget,
) -> Result<HashMap<(usize, usize), &'a Found>, Stop> {
    // by layout, specimen and time, then by panel and test
    let mut of: IndexMap<[&str; 3], Tests> = IndexMap::new();
    for (rep, kept) in reports.iter().enumerate() {
        for (at, r) in kept.results.iter().enumerate() {
            let specimen = if r.own.specimen.is_empty() {
                &kept.specimen
            } else {
                &r.own.specimen
            };
            if r.own.reported.is_empty() || specimen.is_empty() {
                continue;
            }
            let test = [lower(&r.panel), lower(&r.name)];
            b.cells(1 + specimen.len() / 16)?;
            b.hold(2 * (block(test[0].len()) + block(test[1].len())) + 128)?;
            let tests = of.entry([kept.lay.name(), specimen, &r.t]).or_default();
            tests.entry(test).or_default().push((rep, at, r));
        }
    }
    let mut out = HashMap::new();
    for results in of.values().flat_map(IndexMap::values) {
        let mut last: Option<&Found> = None;
        for &(_, _, r) in results {
            if last.is_none_or(|last| r.own.reported > last.own.reported) {
                last = Some(r);
            }
        }
        let Some(last) = last else { continue };
        for &(rep, at, r) in results {
            if first(&r.own.reported, 16) < first(&last.own.reported, 16)
                && (&r.value, &r.unit) != (&last.value, &last.unit)
            {
                out.insert((rep, at), last);
            }
        }
    }
    Ok(out)
}

/// The rows of all the reports, each result once, in the order read
fn rows<'a>(
    reports: &'a [Kept],
    warnings: &mut Vec<Warning>,
    b: &mut Budget,
) -> Result<Vec<Row<'a>>, Stop> {
    let late = superseded(reports, b)?;
    let (mut said, mut left) = (Vec::new(), 0);
    let mut seen = HashSet::new();
    let (mut rows, mut twice) = (Vec::new(), 0_usize);
    for (of, rep) in reports.iter().enumerate() {
        for (at, found) in rep.results.iter().enumerate() {
            if let Some(later) = late.get(&(of, at)) {
                left += 1;
                if said.len() < NAMED {
                    let on = first(&later.own.reported, 10);
                    let line = format!(
                        "{} {} ({} in the report of {on})",
                        found.name, found.value, later.value
                    );
                    b.hold(block(line.len()))?;
                    said.push(line);
                }
                continue;
            }
            let test = [lower(&found.panel), lower(&found.name)];
            b.hold(2 * (block(test[0].len()) + block(test[1].len())) + 2 * size_of::<Row>() + 96)?;
            let ident = (rep.lay.name(), &found.t, test, &found.value, &found.unit);
            if !seen.insert(ident) {
                twice += 1;
                continue;
            }
            // a US lab's decimal point: "1,250" is 1250, and "0,500" isn't read
            let mark = DecimalComma::No;
            let x = crate::import::clinical::value_number_of(&found.value, mark);
            let (range, rest) = range_part(&found.range, mark);
            let (mut lo, mut hi, mut edge) = range_text(&found.range, mark);
            // the cell is the range and nothing else
            if !range.is_empty() && !rest.is_empty() {
                (lo, hi, edge) = (None, None, crate::labs::ranges::Edge::None);
            }
            let bounds = Bounds { lo, hi, edge };
            let flag = kept_flag(&found.flag, x, &bounds, comparator(&found.value));
            rows.push(Row {
                found,
                of,
                rep,
                x,
                bounds,
                flag,
            });
        }
    }
    if left > 0 {
        let s = if left == 1 { "" } else { "s" };
        warnings.push(Warning::Check(format!(
            "Left out {left} result{s} that a later report of the same specimen gives another value: {}.",
            some_of(said, left)
        )));
    }
    if twice > 0 {
        let s = if twice == 1 { "" } else { "s" };
        warnings.push(Warning::Plain(format!(
            "Left out {twice} result{s} that appeared twice (same test, time and value)."
        )));
    }
    Ok(rows)
}

/// What of each report is printed with numbers that can't be read
fn unread_numbers(
    reports: &[Kept],
    rows: &[Row],
    warnings: &mut Vec<Warning>,
    b: &mut Budget,
) -> Result<(), Stop> {
    let mut unread: Vec<[(usize, Vec<String>); 2]> = Vec::new();
    unread.resize_with(reports.len(), Default::default);
    for r in rows {
        let found = r.found;
        let parts = [
            (r.x.is_none() && is_number(&found.value), &found.value),
            (
                r.bounds.lo.is_none()
                    && r.bounds.hi.is_none()
                    && !range_part(&found.range, DecimalComma::Unknown).0.is_empty(),
                &found.range,
            ),
        ];
        let Some(of) = unread.get_mut(r.of) else {
            continue;
        };
        for ((counted, named), (is, said)) in of.iter_mut().zip(parts) {
            if !is {
                continue;
            }
            *counted += 1;
            if named.len() < NAMED {
                let line = format!("{} ({})", found.name, repr(said));
                b.hold(block(line.len()))?;
                named.push(line);
            }
        }
    }
    for (rep, [values, ranges]) in reports.iter().zip(unread) {
        for (value, (n, named)) in [(true, values), (false, ranges)] {
            if n == 0 {
                continue;
            }
            let s = if n == 1 { "" } else { "s" };
            let kept = match (value, n == 1) {
                (true, true) => "couldn't be read as a number, so it was kept as text, not charted",
                (true, false) => {
                    "couldn't be read as a number, so they were kept as text, not charted"
                }
                (false, true) => "couldn't be read, so it isn't used for the flag",
                (false, false) => "couldn't be read, so they aren't used for the flag",
            };
            let what = if value { "value" } else { "range" };
            let line = format!("{}: {n} {what}{s} {kept}: {}.", rep.rel, some_of(named, n));
            b.hold(block(line.len()))?;
            warnings.push(Warning::Plain(line));
        }
    }
    Ok(())
}

/// The report itself, to open beside its results
fn documents(reports: &[Kept], rows: &[Row], out: &mut Events, b: &mut Budget) -> Result<(), Stop> {
    let mut earliest: Vec<Option<&str>> = vec![None; reports.len()];
    for r in rows {
        if let Some(t) = earliest.get_mut(r.of)
            && t.is_none_or(|t| r.found.t.as_str() < t)
        {
            *t = Some(&r.found.t);
        }
    }
    for (rep, t) in reports.iter().zip(earliest) {
        let first_read = rep.results.first().map(|r| r.t.as_str());
        let Some(t) = t.or(first_read) else { continue };
        let label = rep.lay.label();
        let sub = if rep.provider.is_empty() {
            label
        } else {
            &rep.provider
        };
        let title = format!("{label} lab report");
        let detail = object(vec![
            ("type", text("file")),
            ("url", text(&rep.rel)),
            ("ext", text("pdf")),
        ]);
        let extra = vec![("key", text(&rep.key)), ("src", text(rep.lay.source()))];
        out.add([t, "document", &title, sub], detail, extra, b)?;
    }
    Ok(())
}

/// A day's labitems: their ids, their titles and their rows
#[derive(Default)]
struct Day<'r, 'a> {
    ids: Vec<usize>,
    orders: BTreeSet<&'a str>,
    rows: Vec<&'r Row<'a>>,
}

/// What a result's labitem is of: its panel, or its own name for a lone test
fn order_of(found: &Found) -> &str {
    if found.panel.is_empty() {
        &found.name
    } else {
        &found.panel
    }
}

/// One hidden labitem for each panel or lone test, and one event for each day
fn panels(rows: &[Row], out: &mut Events, b: &mut Budget) -> Result<(), Stop> {
    let mut sorted: Vec<&Row> = rows.iter().collect();
    sorted.sort_by_cached_key(|r| {
        (
            r.found.t.as_str(),
            r.rep.lay.name(),
            lower(order_of(r.found)),
        )
    });
    let mut groups: IndexMap<(&str, &str, &str, &str), Vec<&Row>> = IndexMap::new();
    for &r in &sorted {
        let order = order_of(r.found);
        let key = (r.rep.lay.name(), r.specimen(), r.found.t.as_str(), order);
        groups.entry(key).or_default().push(r);
    }
    let mut own = HashSet::new();
    for &(lay, specimen, _, order) in groups.keys() {
        let lowered = lower(order);
        b.hold(2 * block(lowered.len()) + 160)?;
        own.insert((lay, specimen, lowered));
    }
    let mut days: IndexMap<&str, Day> = IndexMap::new();
    let mut used = HashSet::new();
    for (&(lay_name, specimen, t, order), group) in &groups {
        let Some(rep) = group.first().map(|r| r.rep) else {
            continue;
        };
        let lay = rep.lay;
        let provider = group
            .iter()
            .map(|r| &*r.found.own.provider)
            .find(|p| !p.is_empty())
            .unwrap_or_default();
        // a second report's panel in one file keeps the key it had when all were taken for the first's, so a file added
        // before is found as here; its own specimen's where the first report has that panel too
        let head = &*rep.specimen;
        // the first report's specimen number is written out for each panel of the file
        b.cells(1 + (head.len() + order.len()) / 16)?;
        let before = format!("{NAME}:{lay_name}:{head}|{}", lower(order));
        let taken = own.contains(&(lay_name, head, lower(order))) || used.contains(&before);
        let keyed = if taken { specimen } else { head };
        // a result with no number of its own, above the file's first, is keyed by its time
        let numbered = if specimen.is_empty() { "" } else { keyed };
        let mut key = pdf_result_id(lay_name, numbered, order).unwrap_or_else(|| {
            hash_a(
                NAME,
                &[Field::Text(lay_name), Field::Text(t), Field::Text(order)],
            )
        });
        // one specimen number at two times
        if used.contains(&key) {
            key = pdf_repeat_id(&key, t, order);
        }
        b.hold(2 * block(key.len()) + 64)?;
        used.insert(key.clone());
        let status = group
            .iter()
            .map(|r| &*r.found.own.status)
            .find(|s| !s.is_empty() && *s != "Final")
            .unwrap_or("Final");
        let listed = group.iter().map(|r| {
            let r = r.found;
            Value::Array(
                [&r.name, &r.value, &r.unit, &r.range, &r.flag]
                    .map(|s| text(s))
                    .into(),
            )
        });
        let detail = object(vec![
            ("type", text("result")),
            ("order", text(order)),
            ("name", text(order)),
            ("collected", Value::Str(display(t))),
            ("provider", or_null(provider)),
            ("lab", text(lay.label())),
            ("specimen", or_null(specimen)),
            ("status", text(status)),
            ("dx", Value::Array(Vec::new())),
            ("rows", Value::Array(listed.collect())),
            ("report", Value::Array(Vec::new())),
            ("comments", Value::Array(Vec::new())),
            ("src", text(lay.source())),
        ]);
        let sub = if provider.is_empty() {
            lay.label().to_owned()
        } else {
            format!("{} · {provider}", lay.label())
        };
        let flagged = group.iter().filter(|r| !r.found.flag.is_empty()).count();
        let extra = vec![
            ("key", Value::Str(key)),
            ("abn", count(flagged)),
            ("hidden", count(1)),
            ("src", text(lay.source())),
        ];
        let id = out.add([t, "labitem", order, &sub], detail, extra, b)?;
        b.hold(group.len() * 2 * size_of::<&Row>() + 128)?;
        let day = days.entry(first(t, 10)).or_default();
        day.ids.push(id);
        day.orders.insert(order);
        day.rows.extend(group);
    }
    for (date, day) in days {
        let Some(t) = day.rows.iter().map(|r| r.found.t.as_str()).min() else {
            continue;
        };
        let orders: Vec<&str> = day.orders.iter().copied().collect();
        let tags: BTreeSet<&str> = day.rows.iter().map(|r| r.rep.lay.source()).collect();
        let flagged = day.rows.iter().filter(|r| !r.found.flag.is_empty()).count();
        let mut extra = vec![
            ("key", Value::Str(pdf_labday_id(date))),
            ("abn", count(flagged)),
        ];
        if tags.len() == 1 {
            extra.extend(tags.first().map(|&tag| ("src", text(tag))));
        }
        let detail = object(vec![
            ("type", text("labday")),
            (
                "ids",
                Value::Array(day.ids.iter().map(|&i| count(i)).collect()),
            ),
        ]);
        let title = lab_day_title(day.rows.len(), "");
        out.add([t, "lab", &title, &day_sub(&orders)], detail, extra, b)?;
    }
    Ok(())
}

/// The most counted, and of several counted alike the first met
fn most<'a>(counted: &IndexMap<&'a str, usize>) -> Option<&'a str> {
    let mut best: Option<(&str, usize)> = None;
    for (&said, &n) in counted {
        if best.is_none_or(|(_, most)| n > most) {
            best = Some((said, n));
        }
    }
    best.map(|(said, _)| said)
}

struct Series<'r, 'a> {
    base: &'r str,
    unit: &'a str,
    split: bool,
    pts: Vec<&'r Row<'a>>,
    txt: Vec<(&'a str, &'a str)>,
    panels: IndexMap<&'a str, usize>,
}

/// A series for each test: the listed name where the list knows it, else the name as first printed; a test reported in
/// two units has a second series named with its unit
fn series(rows: &[Row], names: &LabNames, b: &mut Budget) -> Result<Value, Stop> {
    let mut sorted: Vec<&Row> = rows.iter().collect();
    sorted.sort_by_key(|r| (r.found.t.as_str(), r.found.name.as_str()));
    let mut spelling: HashMap<String, &str> = HashMap::new();
    for r in &sorted {
        let lowered = lower(&r.found.name);
        b.hold(2 * block(lowered.len()) + 64)?;
        spelling.entry(lowered).or_insert(&r.found.name);
    }
    let mut base: HashMap<(&str, &str), String> = HashMap::new();
    for r in &sorted {
        let (name, panel) = (r.found.name.as_str(), r.found.panel.as_str());
        if base.contains_key(&(name, panel)) {
            continue;
        }
        let known = names.canonical(name, "").is_some_and(|c| !c.is_empty());
        let said = if known {
            names.series(name, "", &[panel], None)
        } else {
            let spelled = spelling.get(&lower(name)).copied();
            spelled.unwrap_or(name).to_owned()
        };
        b.hold(2 * block(said.len()) + 128)?;
        base.insert((name, panel), said);
    }
    let mut units: HashMap<&str, IndexMap<String, usize>> = HashMap::new();
    for r in rows.iter().filter(|r| r.x.is_some()) {
        let Some(said) = base.get(&(r.found.name.as_str(), r.found.panel.as_str())) else {
            continue;
        };
        let unit = unit_key(&r.found.unit);
        b.hold(2 * block(unit.len()) + 96)?;
        *units.entry(said).or_default().entry(unit).or_default() += 1;
    }
    // of each test, the unit its results are most in
    let main: HashMap<&str, (&str, bool)> = units
        .iter()
        .filter_map(|(&said, counted)| {
            let by = counted.iter().map(|(u, &n)| (u.as_str(), n)).collect();
            Some((said, (most(&by)?, counted.len() > 1)))
        })
        .collect();
    // from the order printed again: results of one time and name keep it
    let mut sorted: Vec<&Row> = rows.iter().collect();
    sorted.sort_by_cached_key(|r| (r.found.t.as_str(), lower(&r.found.name)));
    let mut all: IndexMap<String, Series> = IndexMap::new();
    for &r in &sorted {
        let Some(said) = base.get(&(r.found.name.as_str(), r.found.panel.as_str())) else {
            continue;
        };
        let unit = unit_key(&r.found.unit);
        let (main, split) = main.get(said.as_str()).copied().unwrap_or((&unit, false));
        let name = if r.x.is_none() || unit == main {
            said.clone()
        } else if r.found.unit.is_empty() {
            format!("{said} (no unit)")
        } else {
            format!("{said} ({})", r.found.unit)
        };
        b.hold(block(name.len()) + 2 * size_of::<&Row>() + 96)?;
        let series = all.entry(name).or_insert_with(|| Series {
            base: said,
            unit: if r.x.is_some() { &r.found.unit } else { "" },
            split,
            pts: Vec::new(),
            txt: Vec::new(),
            panels: IndexMap::new(),
        });
        if r.x.is_some() {
            if series.unit.is_empty() {
                series.unit = &r.found.unit;
            }
            series.pts.push(r);
        } else {
            series.txt.push((&r.found.t, &r.found.value));
        }
        *series.panels.entry(&r.found.panel).or_default() += 1;
    }
    let mut lines: Vec<(usize, String, Value)> = Vec::new();
    for (name, mut s) in all {
        let known = names.canonical(s.base, "").is_some_and(|c| !c.is_empty());
        let code = known.then(|| names.loinc_of(s.base)).flatten();
        let key = code
            .and_then(|code| pdf_loinc_series(code, s.split.then_some(s.unit)))
            .unwrap_or_else(|| name_unit_series(NAME, &name, s.unit));
        let x = |r: &Row| r.x.map_or(0.0, |x| x.value);
        s.pts.sort_by(|a, b| {
            let time = a.found.t.cmp(&b.found.t);
            time.then_with(|| x(a).partial_cmp(&x(b)).unwrap_or(std::cmp::Ordering::Equal))
        });
        s.txt.sort_unstable();
        let points = s.pts.iter().map(|r| {
            let mut point = vec![
                text(&r.found.t),
                number(r.x),
                number(r.bounds.lo),
                number(r.bounds.hi),
                text(&r.flag),
                text(&r.found.value),
                text(r.rep.lay.source()),
            ];
            if !r.bounds.edge.sign().is_empty() {
                point.push(text(r.bounds.edge.sign()));
            }
            Value::Array(point)
        });
        let n = s.pts.len();
        let mut fields = vec![
            ("name", text(&name)),
            ("key", Value::Str(key)),
            ("unit", text(s.unit)),
            ("panel", text(most(&s.panels).unwrap_or_default())),
            ("n", count(n)),
            ("pts", Value::Array(points.collect())),
            (
                "txt",
                Value::Array(
                    s.txt
                        .iter()
                        .map(|&(t, v)| Value::Array(vec![text(t), text(v)]))
                        .collect(),
                ),
            ),
        ];
        if let Some(code) = code.filter(|code| !code.is_empty()) {
            fields.push(("loinc", text(code)));
        }
        let line = object(fields);
        b.hold(heap(&line) + block(name.len()) + RESULT_BYTES)?;
        lines.push((n, name, line));
    }
    lines.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
    Ok(Value::Array(lines.into_iter().map(|line| line.2).collect()))
}

/// The data of an import of `reports`, and what is said of their results
pub(in crate::import) fn build(
    reports: &[Kept],
    names: &LabNames,
    scan: Option<&Value>,
    warnings: &mut Vec<Warning>,
    b: &mut Budget,
) -> Result<Data, Stop> {
    let rows = rows(reports, warnings, b)?;
    unread_numbers(reports, &rows, warnings, b)?;
    let mut out = Events {
        scan: scan.cloned(),
        ..Events::default()
    };
    // a scanned read's document is stored already
    if scan.is_none() {
        documents(reports, &rows, &mut out, b)?;
    }
    panels(&rows, &mut out, b)?;
    let labs = series(&rows, names, b)?;
    out.events.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.cmp(&b.1)));
    let events = out.events.into_iter().map(|event| event.2).collect();
    Ok(Data::Value(object(vec![
        ("events", Value::Array(events)),
        ("details", Value::Object(out.details)),
        ("labs", labs),
        ("costs", Value::Array(Vec::new())),
    ])))
}
