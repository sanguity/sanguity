//! The questions about units

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::json::{Int, Value, py_str};
use pycompat::text::{casefold, is_space, join_words, lower, split, strip};

use super::labs::{self, Filing};
use crate::calc::units::{
    self, ASKED, Base, Chosen, TARGETS_MOST, UnitChoices, canon, code, exact_form, lab_factor,
    unit_rule,
};
use crate::error::{Limit, LogicError, Refusal};
use crate::keys::names::{name_norm, unit_key};
use crate::labs::names::LabNames;
use crate::labs::names::truthy;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Series};
use crate::snapshot::rows::Rows;
use crate::snapshot::unread::Unread;

const NOT_OFFERED: &str = "That choice isn't offered for these results. Reload the page.";
const NO_TARGET: &str = "Pick one of the tests offered.";
/// What the unit questions of one upload may take: a step for each series looked at and each character of a bracket
/// read, and [`HELD`] for each character of the tests a question offers
const WORK: usize = 350_000_000;
/// A character of a test a question offers, which the plan holds: counted as so many steps
const HELD: usize = 16;
/// The starts of a series' key that is its source's own code of the test
const CODED: [&str; 3] = ["fhir:", "ccda:", "epic-mychart:component|"];
/// Words one panel's name has in one report and not in another; any other may make it another panel
const PANEL_WORDS: [&str; 17] = [
    "with",
    "w",
    "wo",
    "without",
    "and",
    "auto",
    "automated",
    "manual",
    "diff",
    "differential",
    "platelet",
    "platelets",
    "plt",
    "panel",
    "profile",
    "order",
    "complete",
];
const MORE_PANEL_WORDS: [&str; 3] = ["basic", "comprehensive", "reflex"];

/// The work still allowed
struct Work(usize);

impl Work {
    fn take(&mut self, n: usize) -> Result<(), LogicError> {
        self.0 = self
            .0
            .checked_sub(n)
            .ok_or(LogicError::TooMuch(Limit::Review))?;
        Ok(())
    }
}

fn text(value: &str) -> Value {
    Value::Str(value.to_owned())
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn object(value: Option<&Value>) -> Option<&Map> {
    match value {
        Some(Value::Object(map)) => Some(map),
        _ => None,
    }
}

fn list(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn string(value: Option<&Value>) -> Option<&str> {
    match value {
        Some(Value::Str(s)) => Some(s),
        _ => None,
    }
}

fn unit_of(s: &Series) -> &str {
    s.unit.as_deref().unwrap_or_default()
}

fn said(s: &Series, key: &str) -> String {
    match s.rest.get(key) {
        Some(value) if truthy(value) => py_str(value),
        _ => String::new(),
    }
}

/// The name before a last " (<unit>)" in the series' own unit, in any spelling of one form; none for any other
/// bracket, which is part of what the test is or a source's name
fn split_base<'a>(
    name: &'a str,
    unit: &str,
    work: &mut Work,
) -> Result<Option<&'a str>, LogicError> {
    let name = name.trim_end_matches(is_space);
    let unit = unit_key(unit);
    let Some(inside) = name.strip_suffix(')').filter(|_| !unit.is_empty()) else {
        return Ok(None);
    };
    for (at, _) in inside.match_indices(" (") {
        // a place in the name, not its start
        if at == 0 {
            continue;
        }
        let bracket = inside.get(at.saturating_add(2)..).unwrap_or_default();
        work.take(bracket.len())?;
        if unit_key(bracket) == unit {
            let base = name.get(..at).unwrap_or_default();
            let base = base.trim_end_matches(is_space);
            return Ok((!base.is_empty()).then_some(base));
        }
    }
    Ok(None)
}

/// The code a series' source gave its test: its LOINC code, else the local one its key holds
fn source_code(s: &Series) -> Option<String> {
    if let Some(code) = units::loinc(s) {
        return Some(format!("loinc:{code}"));
    }
    let Some(Value::Str(key)) = s.rest.get("key") else {
        return None;
    };
    if !CODED.iter().any(|start| key.starts_with(start)) {
        return None;
    }
    let mut key = key.as_str();
    let reported = said(s, "reported");
    let lowered = lower(key);
    for n in [
        if reported.is_empty() {
            &*s.name
        } else {
            &reported
        },
        &*s.name,
    ] {
        let end = format!("|{}", lower(strip(n)));
        if !strip(n).is_empty() && lowered.ends_with(&end) {
            let cut = key.chars().count().saturating_sub(end.chars().count());
            key = match key.char_indices().nth(cut) {
                Some((at, _)) => key.get(..at).unwrap_or(key),
                None => key,
            };
            break;
        }
    }
    let end = format!("|{}", unit_of(s));
    let cut = (end.len() > 1).then(|| key.strip_suffix(&end)).flatten();
    Some(cut.unwrap_or(key).to_owned())
}

/// The panel a series came in, spelled one way and as reported; empty for none
fn panel(s: &Series) -> (String, String) {
    match s.rest.get("panel") {
        Some(Value::Str(p)) if !strip(p).is_empty() => {
            let words = join_words(p);
            (lower(&words), words)
        }
        _ => (String::new(), String::new()),
    }
}

/// A series' panel and its source's code
struct Marks {
    panel: (String, String),
    code: Option<String>,
}

impl Marks {
    fn of(s: &Series) -> Marks {
        Marks {
            panel: panel(s),
            code: source_code(s),
        }
    }
}

/// The panels and codes of the series a series would be charted with
struct Others {
    /// Each panel spelled one way, and as reported by the last series of it
    panels: BTreeMap<String, String>,
    codes: BTreeSet<String>,
}

impl Others {
    fn of(marks: impl IntoIterator<Item = Marks>) -> Others {
        let mut out = Others {
            panels: BTreeMap::new(),
            codes: BTreeSet::new(),
        };
        for marks in marks {
            out.panels.insert(marks.panel.0, marks.panel.1);
            out.codes.extend(marks.code);
        }
        out
    }
}

/// What tells a series from those it would be charted with
#[derive(Default)]
struct Differs {
    panels: Option<(String, String)>,
    codes: bool,
}

fn differs(mine: &Marks, others: &Others) -> Differs {
    let (theirs, codes) = (&others.panels, &others.codes);
    let mut out = Differs::default();
    if !theirs.contains_key(&mine.panel.0) || (mine.panel.0.is_empty() && theirs.len() > 1) {
        let three: Vec<&str> = theirs
            .iter()
            .filter(|(k, _)| !k.is_empty())
            .map(|(_, v)| v.as_str())
            .take(3)
            .collect();
        out.panels = Some((mine.panel.1.clone(), three.join(", ")));
    }
    out.codes = mine
        .code
        .as_ref()
        .is_some_and(|c| !codes.is_empty() && !codes.contains(c));
    out
}

/// Whether two panels' names are one's: the same, or sharing a word and otherwise differing only in words that don't
/// tell panels apart
fn one_panel(a: &str, b: &str) -> bool {
    let (wa, wb) = (name_norm(a), name_norm(b));
    let (wa, wb): (BTreeSet<&str>, BTreeSet<&str>) = (split(&wa).collect(), split(&wb).collect());
    a == b
        || (wa.intersection(&wb).next().is_some()
            && wa
                .symmetric_difference(&wb)
                .all(|w| PANEL_WORDS.contains(w) || MORE_PANEL_WORDS.contains(w)))
}

/// Whether results of the very name the profile charts, in a unit that converts exactly, are asked about
fn may_be_another(mine: &Marks, others: &Others, work: &mut Work) -> Result<bool, LogicError> {
    if differs(mine, others).codes {
        return Ok(true);
    }
    let mine = &mine.panel.0;
    if mine.is_empty() {
        return Ok(false);
    }
    let mut named = false;
    for theirs in others.panels.keys().filter(|p| !p.is_empty()) {
        work.take(mine.len().saturating_add(theirs.len()))?;
        if one_panel(mine, theirs) {
            return Ok(false);
        }
        named = true;
    }
    Ok(named)
}

/// A stored series of a chart's name
struct Held {
    panel: (String, String),
    code: Option<String>,
    unit: String,
    form: String,
}

/// The profile's series as its imports gave them, by the name they're charted under
struct Stored {
    by: HashMap<String, Vec<Held>>,
    /// What was found in each chart asked about
    found: HashMap<*const Series, Rc<Others>>,
}

impl Stored {
    fn new(rows: &Rows, filing: &Filing, ctx: &Ctx<'_>) -> Result<Stored, LogicError> {
        let (saved, filed) = filing.get(rows, ctx)?;
        let mut by: HashMap<String, Vec<Held>> = HashMap::new();
        let mut unread = Unread::default();
        for one in saved {
            if one.body.get("watch").is_some_and(truthy) {
                continue;
            }
            let series = Series::read(one.body.clone(), &mut unread);
            let name = filed
                .shown(one.id)
                .map_or_else(|| series.name.to_string(), str::to_owned);
            let Marks { panel, code } = Marks::of(&series);
            let unit = unit_of(&series);
            by.entry(name).or_default().push(Held {
                panel,
                code,
                unit: unit.to_owned(),
                form: unit_key(unit),
            });
        }
        Ok(Stored {
            by,
            found: HashMap::new(),
        })
    }

    /// Those in a chart: of its name, in its unit or one that converts to it; with none, the chart itself. Worked out
    /// once a chart.
    fn of(&mut self, chart: &Series, ctx: &Ctx<'_>) -> Rc<Others> {
        let held = self.by.get(&*chart.name).map_or(&[][..], Vec::as_slice);
        let found = self
            .found
            .entry(std::ptr::from_ref(chart))
            .or_insert_with(|| {
                let (canon, form) = (canon(chart, &ctx.shelf.labs), unit_key(unit_of(chart)));
                let mut within = held
                    .iter()
                    .filter(|s| {
                        s.form == form || lab_factor(&canon, &s.unit, unit_of(chart)).is_some()
                    })
                    .peekable();
                let marks = |s: &Held| Marks {
                    panel: s.panel.clone(),
                    code: s.code.clone(),
                };
                Rc::new(if within.peek().is_none() {
                    Others::of([Marks::of(chart)])
                } else {
                    Others::of(within.map(marks))
                })
            });
        Rc::clone(found)
    }
}

/// The profile's charted series of one name that are no watch's
struct Beside<'a> {
    forms: BTreeSet<String>,
    /// The first with results
    first: Option<&'a Series>,
}

fn beside_by_name(have: &[Series]) -> HashMap<&str, Beside<'_>> {
    let mut out: HashMap<&str, Beside<'_>> = HashMap::new();
    for h in have {
        if h.rest.get("watch").is_some_and(truthy) {
            continue;
        }
        let one = out.entry(&h.name).or_insert_with(|| Beside {
            forms: BTreeSet::new(),
            first: None,
        });
        one.forms.insert(unit_key(unit_of(h)));
        if one.first.is_none() && !h.points.is_empty() {
            one.first = Some(h);
        }
    }
    out
}

/// Whether results left under the very name of a series the profile has are charted beside it: in a unit of another
/// form that the chart doesn't convert
fn stays_apart(s: &Series, beside: &HashMap<&str, Beside<'_>>, ctx: &Ctx<'_>) -> bool {
    let names = &ctx.shelf.labs;
    let Some(mine) = beside.get(&*s.name) else {
        return false;
    };
    if mine.forms.contains(&unit_key(unit_of(s))) {
        return false;
    }
    !mine.first.is_some_and(|first| {
        code(first, names) == code(s, names)
            && lab_factor(&canon(s, names), unit_of(s), unit_of(first)).is_some()
    })
}

/// A series that can be a question's chart, or stand for its name in the upload, given whether it has results
fn chart_ok(s: &Series, results: bool) -> bool {
    !s.rest.get("watch").is_some_and(truthy)
        && !s.rest.contains_key(ASKED)
        && matches!(s.rest.get("name"), Some(Value::Null | Value::Str(_)))
        && s.unit.is_some()
        && results
}

/// An upload's lab series that has a name: all but its results, which the questions only count
struct Mine {
    series: Series,
    /// Results and text results
    count: usize,
    results: bool,
    unit: bool,
}

fn upload(value: &Value, target: Option<&str>) -> Option<Mine> {
    let map = object(Some(value))?;
    let mut kept: Map = map
        .iter()
        .filter(|(key, _)| !matches!(key.as_str(), "pts" | "txt"))
        .map(|(key, value)| (key.as_str().to_owned(), value.clone()))
        .collect();
    if let Some(target) = target {
        labs::rename(&mut kept, target);
    }
    string(kept.get("name"))?;
    let unit = string(kept.get("unit")).is_some();
    let points = list(map.get("pts")).len();
    Some(Mine {
        series: Series::read(kept, &mut Unread::default()),
        count: points.saturating_add(list(map.get("txt")).len()),
        results: points > 0,
        unit,
    })
}

/// An upload's lab series as `lab_plan` names them without asking
fn named_by(data: &Value, lab_plan: &Value) -> Vec<Option<Mine>> {
    let auto = object(Some(lab_plan)).and_then(|p| object(p.get("auto")));
    let picked: HashMap<&str, &str> = auto
        .into_iter()
        .flat_map(Map::iter)
        .filter_map(|(k, v)| Some((k.as_str(), string(Some(v)).filter(|t| !t.is_empty())?)))
        .collect();
    list(object(Some(data)).and_then(|d| d.get("labs")))
        .iter()
        .enumerate()
        .map(|(i, s)| upload(s, picked.get(format!("s:{i}").as_str()).copied()))
        .collect()
}

/// The name each question of a test and a unit's form was kept apart under before
fn asked_before(have: &[Series]) -> HashMap<(&str, String), &str> {
    let mut out = HashMap::new();
    for h in have {
        if let Some(test) = object(h.rest.get(ASKED)).and_then(|a| string(a.get("test"))) {
            out.entry((test, unit_key(unit_of(h)))).or_insert(&*h.name);
        }
    }
    out
}

fn apart_name(
    before: &HashMap<(&str, String), &str>,
    test: &str,
    unit: &str,
    form: &str,
) -> String {
    match before.get(&(test, form.to_owned())) {
        Some(name) => (*name).to_owned(),
        None => format!("{test} ({})", strip(unit)),
    }
}

/// A series that may be offered as another test
struct Candidate<'a> {
    name: &'a str,
    unit: &'a str,
    form: String,
    rule: Option<&'static str>,
    base: Option<Base>,
}

/// The series of the profile and the upload that may be offered: the first of each name, by name
fn candidates<'a>(
    labs: impl Iterator<Item = (&'a Series, bool)>,
    names: &LabNames,
) -> Vec<Candidate<'a>> {
    let mut seen = BTreeSet::new();
    let mut out = Vec::new();
    for (series, results) in labs {
        let vitals = matches!(series.rest.get("panel"), Some(Value::Str(p)) if p == "Vitals");
        if series.rest.get("watch").is_some_and(truthy) || vitals || series.rest.contains_key(ASKED)
        {
            continue;
        }
        let name = match series.rest.get("name") {
            _ if !series.name.is_empty() => Some(&*series.name),
            Some(Value::Str(name)) => Some(name.as_str()),
            _ => None,
        };
        let (Some(name), Some(unit)) = (name, series.unit.as_deref()) else {
            continue;
        };
        if !results || !seen.insert(name) {
            continue;
        }
        let rule = unit_rule(&canon(series, names));
        out.push(Candidate {
            name,
            unit,
            form: unit_key(unit),
            rule,
            base: exact_form(rule, unit).map(|(base, _)| base),
        });
    }
    out.sort_by_cached_key(|c| casefold(c.name));
    out
}

/// The tests results of `test` in `unit` may be said to be, as [`units::unit_targets`] finds them: at most
/// [`TARGETS_MOST`], each with its unit
fn targets_of(
    every: &[Candidate<'_>],
    test: &str,
    unit: &str,
    skip: [&str; 2],
    work: &mut Work,
) -> Result<Vec<Value>, LogicError> {
    let form = unit_key(unit);
    // the unit's base by each rule met
    let mut bases: Vec<(Option<&str>, Option<Base>)> = Vec::new();
    let mut out = Vec::new();
    for c in every {
        if out.len() >= TARGETS_MOST {
            break;
        }
        work.take(1)?;
        if c.name == test || skip.contains(&c.name) {
            continue;
        }
        let converts = c.form == form || {
            if !bases.iter().any(|(rule, _)| *rule == c.rule) {
                work.take(unit.len())?;
                bases.push((c.rule, exact_form(c.rule, unit).map(|(base, _)| base)));
            }
            let mine = bases.iter().find(|(rule, _)| *rule == c.rule);
            mine.is_some_and(|(_, base)| base.is_some() && *base == c.base)
        };
        if converts {
            work.take(
                c.name
                    .len()
                    .saturating_add(c.unit.len())
                    .saturating_mul(HELD),
            )?;
            let one: Map = [("name", text(c.name)), ("unit", text(c.unit))]
                .into_iter()
                .collect();
            out.push(Value::Object(one));
        }
    }
    Ok(out)
}

/// A name in its own letter case, else the first of any
struct ByName<'a> {
    own: HashMap<&'a str, &'a Series>,
    folded: HashMap<String, &'a Series>,
}

impl<'a> ByName<'a> {
    fn of(&self, name: &str) -> Option<&'a Series> {
        let own = self.own.get(name).copied();
        own.or_else(|| self.folded.get(&casefold(name)).copied())
    }
}

/// A question, and what it is grouped by
struct Question {
    entry: Map,
    of: Vec<usize>,
    n: usize,
    sure: bool,
}

type Group = (bool, String, String, bool, Option<(String, Option<String>)>);

fn note(differs: &Differs, into: &mut Map) {
    if let Some((mine, theirs)) = &differs.panels
        && !into.contains_key("panels")
    {
        into.insert("panels", Value::Array(vec![text(mine), text(theirs)]));
    }
    if differs.codes {
        into.insert("codes", Value::Bool(true));
    }
}

/// `(the lab names' plan without the splits the questions took, {"asked", "ids"})`. `have`: the profile's assembled
/// lab series. `one_choice`: ask too where keeping them apart is all there is to choose (typed in).
pub fn plan(
    rows: &Rows,
    filing: &Filing,
    data: &Value,
    lab_plan: &Value,
    have: &[Series],
    one_choice: bool,
    ctx: &Ctx<'_>,
) -> Result<(Value, Value), LogicError> {
    let names = &ctx.shelf.labs;
    let named = named_by(data, lab_plan);
    let listed = list(object(Some(lab_plan)).and_then(|p| p.get("listed")));
    let reference_of =
        |e: &Value| object(Some(e)).and_then(|e| string(e.get("ref")).map(str::to_owned));
    let pending: BTreeSet<String> = listed
        .iter()
        .filter(|e| {
            object(Some(e)).is_some_and(|e| {
                !e.get("before").is_some_and(truthy) && !e.get("same").is_some_and(truthy)
            })
        })
        .filter_map(reference_of)
        .collect();
    let remembered: BTreeSet<&str> = object(Some(lab_plan))
        .and_then(|p| object(p.get("ids")))
        .into_iter()
        .flat_map(|ids| ids.iter().map(|(k, _)| k.as_str()))
        .collect();

    let mut charts = ByName {
        own: HashMap::new(),
        folded: HashMap::new(),
    };
    for s in have.iter().filter(|s| chart_ok(s, !s.points.is_empty())) {
        if !charts.own.contains_key(&*s.name) {
            charts.own.insert(&s.name, s);
            charts.folded.entry(casefold(&s.name)).or_insert(s);
        }
    }
    // the upload's first series of each name, and of each name in any letter case
    let mut mine: IndexMap<&str, &Series> = IndexMap::new();
    for m in named
        .iter()
        .flatten()
        .filter(|m| chart_ok(&m.series, m.results))
    {
        mine.entry(&m.series.name).or_insert(&m.series);
    }
    let mut first_of: HashMap<String, &Series> = HashMap::new();
    for (n, s) in &mine {
        first_of.entry(casefold(n)).or_insert(s);
    }
    let mut stored: Option<Stored> = None;
    let mut stored_of = |chart: &Series| -> Result<Rc<Others>, LogicError> {
        if stored.is_none() {
            stored = Some(Stored::new(rows, filing, ctx)?);
        }
        let stored = stored.as_mut().ok_or(LogicError::Taken)?;
        Ok(stored.of(chart, ctx))
    };
    let chosen = UnitChoices::of(&rows.unit_choices, ctx.pepper);
    let mut every: Option<Vec<Candidate<'_>>> = None;
    let mut work = Work(WORK);
    let before = asked_before(have);
    let mut groups: IndexMap<Group, Question> = IndexMap::new();
    let mut ids = BTreeSet::new();
    let (mut taken, mut apart_before, mut alias_before) =
        (BTreeSet::new(), BTreeSet::new(), BTreeSet::new());

    for (i, m) in named.iter().enumerate() {
        let Some(m) = m else { continue };
        let s = &m.series;
        if s.rest.get("watch").is_some_and(truthy) || !m.unit || m.count == 0 {
            continue;
        }
        let reference = format!("s:{i}");
        let form = unit_key(unit_of(s));
        let mine_marks = Marks::of(s);
        let base = split_base(&s.name, unit_of(s), &mut work)?;
        let mut name: &str = base.unwrap_or_default();
        let mut main = base.and_then(|b| {
            mine.get(b)
                .copied()
                .or_else(|| first_of.get(&casefold(b)).copied())
        });
        if main.is_none() && !charts.own.contains_key(&*s.name) {
            // "QUIXOTIN" in mg/L beside "Quixotin" in ng/mL
            name = &s.name;
            main = first_of
                .get(&casefold(&s.name))
                .copied()
                .filter(|m| unit_key(unit_of(m)) != form);
        }
        // names in two letter cases that their source codes apart are two tests
        let beside_main = main.map(|m| Others::of([Marks::of(m)]));
        if let Some(m) = main
            && &*m.name != name
            && beside_main
                .as_ref()
                .is_some_and(|o| differs(&mine_marks, o).codes)
        {
            main = None;
        }
        let split = match main {
            Some(main) if !std::ptr::eq(main, s) => {
                let mut renamed = s.clone();
                renamed.name = name.into();
                code(&renamed, names) == code(main, names)
            }
            _ => false,
        };
        let chart = if split {
            let main_name = main.map_or("", |m| &*m.name);
            let mut f = charts
                .own
                .get(name)
                .copied()
                .or_else(|| charts.own.get(main_name).copied())
                .or_else(|| charts.of(name));
            if let Some(found) = f
                && &*found.name != name
                && differs(&mine_marks, &*stored_of(found)?).codes
            {
                f = None;
            }
            f.or(main)
        } else {
            if pending.contains(&reference) {
                continue;
            }
            name = &s.name;
            main = None;
            let mut f = charts.of(name);
            if let Some(found) = f
                && &*found.name != name
                && differs(&mine_marks, &*stored_of(found)?).codes
            {
                f = None;
            }
            f
        };
        let Some(f) = chart else { continue };
        if std::ptr::eq(f, s) {
            continue;
        }
        let test: &str = &f.name;
        // what the chart's own fields take to read, for each series held against it
        work.take(test.len().saturating_add(unit_of(f).len()))?;
        // the profile charts it in another letter case
        let renames = !split && test != name;
        let cased = test != name;
        if (split || renames) && remembered.contains(reference.as_str()) {
            continue;
        }
        let mut t = s.clone();
        t.name = test.into();
        let same = split
            && !form.is_empty()
            && form == unit_key(unit_of(f))
            && code(&t, names) == code(f, names);
        // a split in its chart's own unit has a factor of 1
        let pair = if same {
            Some((code(&t, names), true))
        } else {
            units::pair(&t, f, names).map(|p| (p.code, p.factor.is_some()))
        };
        let Some((loinc, exact)) = pair else { continue };
        // its chart's by its name: apart, it's given a name of its own
        let moves = !split && !renames && exact;
        if moves
            && (remembered.contains(reference.as_str())
                || !may_be_another(&mine_marks, &*stored_of(f)?, &mut work)?)
        {
            continue;
        }
        if !split && !exact {
            let c = chosen.get(test, loinc.as_deref(), unit_of(s));
            let said = units::holds(c, &canon(&t, names), unit_of(s), unit_of(f));
            // the same unit, in another letter case, is asked about, to be renamed
            if let Some(said) = said
                && (said == Chosen::Apart || !renames)
            {
                ids.extend(c.and_then(|c| c.id));
                let before = if said == Chosen::Apart {
                    &mut apart_before
                } else {
                    &mut alias_before
                };
                before.insert(reference.clone());
                continue;
            }
        }
        let mut told = Map::new();
        // one in its chart's own unit is that chart's or not, whatever the upload has beside it in another
        let own_chart = main.is_some_and(|m| std::ptr::eq(m, f));
        if let Some(main) = main.filter(|_| !same || own_chart) {
            note(
                &differs(&mine_marks, &Others::of([Marks::of(main)])),
                &mut told,
            );
        }
        if !own_chart {
            note(&differs(&mine_marks, &*stored_of(f)?), &mut told);
        }
        if cased {
            told.insert("cased", Value::Bool(true));
        }
        // an exact pair's answer charts results as converted: another panel or code is a question of its own
        let apart_key = exact.then(|| (mine_marks.panel.0.clone(), mine_marks.code.clone()));
        let key = (split, test.to_owned(), form.clone(), renames, apart_key);
        if let Some(e) = groups.get_mut(&key) {
            e.of.push(i);
            e.n = e.n.saturating_add(m.count);
            e.sure = e.sure && told.is_empty();
            for (k, v) in told.iter() {
                if !e.entry.contains_key(k.as_str()) {
                    e.entry.insert(k.as_str().to_owned(), v.clone());
                }
            }
            if split && pending.contains(&reference) {
                taken.insert(reference);
            }
            continue;
        }
        let may_alias =
            !exact && units::may_alias(&canon(&t, names), unit_of(s), unit_of(f), false);
        let targets = if exact {
            Vec::new()
        } else {
            let every = every.get_or_insert_with(|| {
                let charted = have.iter().map(|h| (h, !h.points.is_empty()));
                let mine = named.iter().flatten().map(|m| (&m.series, m.results));
                candidates(charted.chain(mine), names)
            });
            let skip = [&*s.name, main.map_or(test, |m| &*m.name)];
            targets_of(every, test, unit_of(s), skip, &mut work)?
        };
        if split && !exact && !may_alias && targets.is_empty() && !one_choice {
            continue;
        }
        if split && pending.contains(&reference) {
            taken.insert(reference);
        }
        let mut apart = if !split && !renames {
            apart_name(&before, test, unit_of(s), &form)
        } else {
            s.name.to_string()
        };
        // kept apart before, in another letter case: that chart, not a second
        if exact
            && let Some(own) = charts.of(&apart)
            && &*own.name != test
            && unit_key(unit_of(own)) == form
        {
            apart = own.name.to_string();
        }
        let mut entry: Map = [
            ("ref", text(&format!("u:{i}"))),
            ("of", Value::Null),
            ("kind", text(if split { "split" } else { "chart" })),
            ("test", text(test)),
            ("name", text(&s.name)),
            ("unit", text(strip(unit_of(s)))),
            ("to_unit", text(unit_of(f))),
            ("loinc", loinc.as_deref().map_or(Value::Null, text)),
            ("n", Value::Null),
            ("exact", Value::Bool(exact)),
            ("sure", Value::Null),
            ("may_alias", Value::Bool(may_alias)),
            ("targets", Value::Array(targets)),
            ("apart", text(&apart)),
            // its chart comes with this upload
            (
                "new_chart",
                Value::Bool(split && !charts.own.contains_key(test)),
            ),
            ("renames", Value::Bool(renames)),
            ("moves", Value::Bool(moves)),
        ]
        .into_iter()
        .collect();
        if same {
            entry.insert("same", text(if own_chart { "import" } else { "profile" }));
        }
        let sure = exact && told.is_empty();
        for (k, v) in told.iter() {
            entry.insert(k.as_str().to_owned(), v.clone());
        }
        let question = Question {
            entry,
            of: vec![i],
            n: m.count,
            sure,
        };
        groups.insert(key, question);
    }

    let in_question: BTreeSet<String> = groups
        .values()
        .flat_map(|q| q.of.iter().map(|i| format!("s:{i}")))
        .collect();
    let mut plan = lab_plan.clone();
    let mut beside = None;
    if let Value::Object(map) = &mut plan
        && let Some(Value::Array(entries)) = map.get_mut("listed")
    {
        if !taken.is_empty() {
            entries.retain(|e| !reference_of(e).is_some_and(|r| taken.contains(&r)));
        }
        for e in entries.iter_mut() {
            let Value::Object(e) = e else { continue };
            if !e.get("same").is_some_and(truthy) {
                continue;
            }
            let Some(reference) = string(e.get("ref")).map(str::to_owned) else {
                continue;
            };
            let mark = if in_question.contains(&reference) {
                Some("asked")
            } else if apart_before.contains(&reference) {
                Some("kept_apart")
            } else if e.get("same") == e.get("name") && !alias_before.contains(&reference) {
                let series = reference
                    .strip_prefix("s:")
                    .and_then(|i| named.get(i.parse::<usize>().ok()?)?.as_ref());
                let beside = beside.get_or_insert_with(|| beside_by_name(have));
                series
                    .is_some_and(|m| stays_apart(&m.series, beside, ctx))
                    .then_some("own_chart")
            } else {
                None
            };
            if let Some(mark) = mark {
                e.insert(mark, Value::Bool(true));
            }
        }
        let none = entries.is_empty();
        if !taken.is_empty() && none {
            map.insert("targets", Value::Array(Vec::new()));
        }
    }
    let mut asked: Vec<Question> = groups.into_values().collect();
    asked.sort_by_cached_key(|q| {
        let of = |key| casefold(string(q.entry.get(key)).unwrap_or_default());
        (of("test"), of("unit"))
    });
    let asked = asked
        .into_iter()
        .map(|mut q| {
            q.entry
                .insert("of", Value::Array(q.of.iter().map(|&i| int(i)).collect()));
            q.entry.insert("n", int(q.n));
            q.entry.insert("sure", Value::Bool(q.sure));
            Value::Object(q.entry)
        })
        .collect();
    let ids = ids
        .into_iter()
        .map(|id| Value::Int(Int::Small(id)))
        .collect();
    let questions: Map = [("asked", Value::Array(asked)), ("ids", Value::Array(ids))]
        .into_iter()
        .collect();
    Ok((plan, Value::Object(questions)))
}

/// The questions of a units' plan
fn asked(plan: &Value) -> &[Value] {
    list(object(Some(plan)).and_then(|p| p.get("asked")))
}

fn place(reference: &str) -> Option<usize> {
    reference.get(2..)?.parse().ok()
}

/// The series refs a person filed under another series than the one of their name, in a row a question is asked
/// beside: the question isn't about them any more
pub fn elsewhere(listed: &Value, sent: &[(String, Option<String>)]) -> BTreeSet<String> {
    let sent: HashMap<&str, &str> = sent
        .iter()
        .filter_map(|(r, t)| Some((r.as_str(), t.as_deref().filter(|t| !t.is_empty())?)))
        .collect();
    list(Some(listed))
        .iter()
        .filter_map(|e| {
            let e = object(Some(e)).filter(|e| e.get("asked").is_some_and(truthy))?;
            let reference = string(e.get("ref"))?;
            let target = sent.get(reference)?;
            let same = string(e.get("same")).unwrap_or_default();
            (casefold(target) != casefold(same)).then(|| reference.to_owned())
        })
        .collect()
}

/// A question's rows: those it says, else the one its ref names
fn rows_of(e: &Map) -> Vec<Value> {
    let of = list(e.get("of"));
    if !of.is_empty() {
        return of.to_vec();
    }
    let named = string(e.get("ref")).and_then(place);
    named.into_iter().map(int).collect()
}

fn index(value: &Value) -> Option<usize> {
    match value {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(),
        _ => None,
    }
}

/// `plan` with the questions of `asked`, each changed by `keep`, which gives none for one that goes
fn with_asked(plan: &Value, keep: impl Fn(&Map) -> Option<Map>) -> Value {
    let kept = asked(plan)
        .iter()
        .filter_map(|e| keep(object(Some(e))?).map(Value::Object))
        .collect();
    let mut out = object(Some(plan)).cloned().unwrap_or_default();
    out.insert("asked", Value::Array(kept));
    Value::Object(out)
}

/// The refs of the rows listed beside a question ("asked") that its answer keeps apart under their own name, `picks`
/// being [`choices`]' answer: what was sent for one in the lab names' table is dropped
pub fn stays(listed: &Value, picks: &Value) -> BTreeSet<String> {
    let part = |key| object(object(Some(picks)).and_then(|p| p.get(key)));
    let (keep, rename) = (part("keep"), part("rename"));
    list(Some(listed))
        .iter()
        .filter_map(|e| {
            let e = object(Some(e)).filter(|e| e.get("asked").is_some_and(truthy))?;
            let reference = string(e.get("ref"))?;
            let kept = keep.is_some_and(|k| k.contains_key(reference));
            let renamed = rename.is_some_and(|r| r.contains_key(reference));
            (kept && !renamed).then(|| reference.to_owned())
        })
        .collect()
}

/// The questions less the series `refs`: one goes only when none of its rows is left
pub fn without(plan: &Value, refs: &BTreeSet<String>) -> Value {
    if refs.is_empty() {
        return plan.clone();
    }
    with_asked(plan, |e| {
        let of: Vec<Value> = rows_of(e)
            .into_iter()
            .filter(|i| !index(i).is_some_and(|i| refs.contains(&format!("s:{i}"))))
            .collect();
        if of.is_empty() {
            return None;
        }
        let mut e = e.clone();
        e.insert("of", Value::Array(of));
        Some(e)
    })
}

fn must_answer(e: &Map) -> bool {
    e.get("exact").is_some_and(truthy) && !e.get("sure").is_some_and(truthy)
}

/// The first question that has to be answered (an exact pair that isn't sure) and isn't among the refs answered
pub fn unpicked<'a>(asked: &'a [Value], sent: &BTreeSet<String>) -> Option<&'a Map> {
    asked
        .iter()
        .filter_map(|e| object(Some(e)))
        .find(|e| must_answer(e) && !string(e.get("ref")).is_some_and(|r| sent.contains(r)))
}

fn old(e: &Map) -> bool {
    e.get("exact").is_some_and(truthy) && !e.contains_key("sure")
}

/// Whether questions were planned before an exact pair said if it's sure, so that an answer to one says nothing
pub fn outdated(asked: &[Value]) -> bool {
    asked.iter().filter_map(|e| object(Some(e))).any(old)
}

/// A stored plan less the series its two-unit questions held that aren't the test in its own unit, and less an exact
/// pair [`outdated`] finds
pub fn recheck(plan: &Value, data: &Value, lab_plan: &Value) -> Value {
    let split = |e: &Map| string(e.get("kind")) == Some("split");
    let any = asked(plan)
        .iter()
        .filter_map(|e| object(Some(e)))
        .any(|e| split(e) || old(e));
    if !any {
        return plan.clone();
    }
    let named = named_by(data, lab_plan);
    let own = |i: &Value, test: &str| {
        let Some(m) = index(i).and_then(|i| named.get(i)?.as_ref()) else {
            return false;
        };
        let (name, test) = (&*m.series.name, casefold(test));
        // the rows of a stored question, each read when it was asked
        let base = split_base(name, unit_of(&m.series), &mut Work(usize::MAX));
        test == casefold(name) || test == casefold(base.unwrap_or_default().unwrap_or_default())
    };
    with_asked(plan, |e| {
        let mut e = e.clone();
        if split(&e) {
            let test = string(e.get("test")).unwrap_or_default().to_owned();
            let of = list(e.get("of"))
                .iter()
                .filter(|i| own(i, &test))
                .cloned()
                .collect();
            e.insert("of", Value::Array(of));
        }
        (!list(e.get("of")).is_empty() && !old(&e)).then_some(e)
    })
}

/// A question as the review's summary and page have it: without what only the save reads
pub fn public(entry: &Map) -> Map {
    entry
        .iter()
        .filter(|(k, _)| !matches!(k.as_str(), "of" | "new_chart" | "renames" | "moves"))
        .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
        .collect()
}

/// The choices a question offers
fn offers(e: &Map) -> Vec<&'static str> {
    if e.get("exact").is_some_and(truthy) {
        return vec!["together", "apart"];
    }
    let mut out = vec!["apart"];
    if e.get("may_alias").is_some_and(truthy) {
        out.push("alias");
    }
    if e.get("targets").is_some_and(truthy) {
        out.push("other");
    }
    out
}

/// The test offered that `target` names, its spaces evened out
fn target_of(e: &Map, target: Option<&Value>) -> Option<String> {
    let clean = |s: &str| -> String { join_words(s).chars().take(120).collect() };
    let wanted = clean(&py_str(target.filter(|t| !matches!(t, Value::Null))?));
    if wanted.is_empty() {
        return None;
    }
    list(e.get("targets"))
        .iter()
        .rev()
        .filter_map(|t| string(object(Some(t))?.get("name")))
        .find(|name| !name.is_empty() && clean(name) == wanted)
        .map(str::to_owned)
}

/// The picks a confirm sent (`{ref: {"choice", "target"?}}`) held to the questions its review asked; a ref not asked is
/// dropped
pub fn check_sent(asked: &[Value], sent: &Value) -> Result<Value, LogicError> {
    let by: HashMap<&str, &Map> = asked
        .iter()
        .filter_map(|e| {
            let e = object(Some(e))?;
            Some((string(e.get("ref"))?, e))
        })
        .collect();
    let mut out = Map::new();
    for (reference, v) in object(Some(sent)).into_iter().flat_map(Map::iter) {
        let Some(e) = by.get(reference.as_str()) else {
            continue;
        };
        let choice = object(Some(v)).and_then(|v| string(v.get("choice")));
        let Some(choice) = choice.filter(|c| offers(e).contains(c)) else {
            return Err(LogicError::Refused(Refusal(NOT_OFFERED)));
        };
        let mut picked: Map = [("choice", text(choice))].into_iter().collect();
        if choice == "other" {
            let target = target_of(e, object(Some(v)).and_then(|v| v.get("target")));
            let Some(target) = target else {
                return Err(LogicError::Refused(Refusal(NO_TARGET)));
            };
            picked.insert("target", text(&target));
        }
        out.insert(reference.as_str().to_owned(), Value::Object(picked));
    }
    Ok(Value::Object(out))
}

fn field(e: &Map, key: &str) -> Value {
    e.get(key).cloned().unwrap_or(Value::Null)
}

/// What the save does with what was sent: `{"rename": {ref: name}, "keep": {ref: name or null}, "unit": [[test, code,
/// unit, choice, to_unit]], "n"}`. A pick the question doesn't offer is left out.
pub fn choices(plan: &Value, sent: &Value) -> Value {
    let (mut rename, mut keep, mut unit) = (Map::new(), Map::new(), Vec::new());
    let mut n = 0;
    for e in asked(plan).iter().filter_map(|e| object(Some(e))) {
        let reference = string(e.get("ref")).unwrap_or_default();
        let Some(v) = object(object(Some(sent)).and_then(|s| s.get(reference))) else {
            continue;
        };
        let Some(choice) = string(v.get("choice")).filter(|c| offers(e).contains(c)) else {
            continue;
        };
        let of: Vec<String> = list(e.get("of"))
            .iter()
            .filter_map(|i| index(i).map(|i| format!("s:{i}")))
            .collect();
        let of_unit = |from: &str, to: &str, said: &str| {
            let (test, loinc) = (field(e, "test"), field(e, "loinc"));
            Value::Array(vec![test, loinc, field(e, from), text(said), field(e, to)])
        };
        let set = |to: &mut Map, value: &Value| {
            for reference in &of {
                to.insert(reference.clone(), value.clone());
            }
        };
        let is = |key| e.get(key).is_some_and(truthy);
        if choice == "other" {
            let Some(target) = target_of(e, v.get("target")) else {
                continue;
            };
            set(&mut rename, &text(&target));
            set(&mut keep, &text(&target));
        } else if string(e.get("kind")) == Some("chart") && !is("renames") && !is("moves") {
            unit.push(of_unit("unit", "to_unit", choice));
        } else {
            if matches!(choice, "together" | "alias") {
                set(&mut rename, &field(e, "test"));
                set(&mut keep, &field(e, "test"));
            } else {
                // null: under the name it has
                let own = e
                    .get("apart")
                    .filter(|a| !matches!(a, Value::Null) && Some(*a) != e.get("name"));
                let own = own.cloned().unwrap_or(Value::Null);
                set(&mut keep, &own);
                if truthy(&own) {
                    set(&mut rename, &own);
                }
            }
            if choice == "alias" {
                unit.push(of_unit("unit", "to_unit", "alias"));
                // either may be the chart's first series once saved
                if is("new_chart") {
                    unit.push(of_unit("to_unit", "unit", "alias"));
                }
            }
        }
        n += 1;
    }
    let out: Map = [
        ("rename", Value::Object(rename)),
        ("keep", Value::Object(keep)),
        ("unit", Value::Array(unit)),
        ("n", int(n)),
    ]
    .into_iter()
    .collect();
    Value::Object(out)
}
