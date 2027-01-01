//! Lab results: one hidden report for each panel and day under the day's event, and a series for each test

use std::borrow::Cow;
use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Int, Object, Value, py_str};
use pycompat::number::round_to;
use pycompat::text::{first, lower, strip};

use super::events::{Event, Made, number, object, text};
use super::refusal::CarespaceRefusal;
use crate::Edition;
use crate::import::ccda::{heap, hold_noted};
use crate::import::clinical::{lab_day_title, text_results, value_number};
use crate::import::limits::{RESULT_BYTES, SERIES_BYTES};
use crate::import::shared::{CANT_BE_ADDED, Left, Names};
use crate::import::{Ask, Budget, Refusal, Rel, Stop};
use crate::keys::names::unit_split;
use crate::labs::build::day_sub;
use crate::labs::days::{iso, says_a_date, ymd};
use crate::labs::names::truthy;
use crate::labs::number::{Comparator, DecimalComma, Number, comparator};
use crate::labs::ranges::{Bounds, Edge, kept_flag_of, range_edge, range_text, report_flag_of};
use crate::labs::row::block;

/// The name of a panel that gives none
const UNNAMED_PANEL: &str = "Lab panel";

/// A panel's id as Python compares the keys of a dict: a number by what it is worth
#[derive(PartialEq, Eq, Hash)]
enum PanelId<'a> {
    None,
    Number(Cow<'a, str>),
    Text(&'a str),
}

/// None for a list or an object, which 0.4.2 can't look a panel up by
fn panel_id(id: Option<&Value>) -> Option<PanelId<'_>> {
    Some(match id {
        None | Some(Value::Null) => PanelId::None,
        Some(Value::Bool(b)) => PanelId::Number(if *b { "1" } else { "0" }.into()),
        Some(Value::Int(n)) => PanelId::Number(digits(n)),
        Some(Value::Float(x) | Value::Decimal(x, _)) => PanelId::Number(written(*x).into()),
        Some(Value::Str(s)) => PanelId::Text(s),
        Some(Value::Array(_) | Value::Object(_)) => return None,
    })
}

fn digits(n: &Int) -> Cow<'_, str> {
    match n {
        Int::Small(n) => n.to_string().into(),
        Int::Big(digits) => Cow::Borrowed(digits),
    }
}

/// A float so that one worth a whole number is written as that number is
fn written(x: f64) -> String {
    if x == 0.0 {
        "0".to_owned()
    } else if x.fract() == 0.0 {
        format!("{x:.0}")
    } else {
        format!("f{}", x.to_bits())
    }
}

/// The panels by their ids, each with what it is called
pub(super) struct Panels<'a>(HashMap<PanelId<'a>, Option<&'a Value>>);

impl<'a> Panels<'a> {
    pub fn of(panels: &'a [Object], rel: &Rel, b: &mut Budget) -> Result<Panels<'a>, Stop> {
        let mut by_id = HashMap::new();
        for panel in panels {
            let id = panel_id(panel.get("id")).ok_or_else(|| unexpected(rel))?;
            // a number's digits are written out; a text is the panel's own
            let written = match &id {
                PanelId::Number(Cow::Owned(written)) => block(written.len()),
                _ => 0,
            };
            b.hold(2 * size_of::<(PanelId, Option<&Value>)>() + written)?;
            by_id.insert(id, panel.get("testName"));
        }
        Ok(Panels(by_id))
    }
}

fn unexpected(rel: &Rel) -> Stop {
    Refusal::Carespace(CarespaceRefusal::Unexpected { rel: rel.clone() }).into()
}

/// A field that says something
fn said<'a>(record: &'a Object, field: &str) -> Option<&'a Value> {
    record.get(field).filter(|v| truthy(v))
}

/// `str(v or "")`
fn words_of(v: Option<&Value>) -> String {
    v.filter(|v| truthy(v)).map(py_str).unwrap_or_default()
}

/// A limit of a range as it is given, and as it is compared with a number
struct Limit {
    given: Value,
    number: Option<Number>,
    /// A text, a list or an object: comparing a number with one stops 0.4.2
    incomparable: bool,
}

impl Limit {
    fn of(given: Option<&Value>) -> Limit {
        let given = given.cloned().unwrap_or(Value::Null);
        let at = |value, whole| Some(Number { value, whole });
        let (number, incomparable) = match &given {
            Value::Null => (None, false),
            Value::Bool(b) => (at(f64::from(u8::from(*b)), true), false),
            Value::Int(n) => {
                // one past every float is past every value too
                let past = if digits(n).starts_with('-') {
                    f64::NEG_INFINITY
                } else {
                    f64::INFINITY
                };
                (at(n.to_f64().unwrap_or(past), true), false)
            }
            Value::Float(x) | Value::Decimal(x, _) => (at(*x, false), false),
            Value::Str(_) | Value::Array(_) | Value::Object(_) => (at(f64::NAN, false), true),
        };
        Limit {
            given,
            number,
            incomparable,
        }
    }

    /// A limit read from a range's text
    fn read(number: Option<Number>) -> Limit {
        Limit {
            given: number.map_or(Value::Null, held_as),
            number,
            incomparable: false,
        }
    }
}

/// A number as Python holds it: an int for a whole one
pub(super) fn held_as(x: Number) -> Value {
    if x.whole {
        crate::labs::number::whole(x.value)
    } else {
        Value::Float(x.value)
    }
}

/// Whether the flag can't be worked out as the value is to be compared with a limit that isn't a number
fn stops(flags: &[&str], x: Number, lo: &Limit, hi: &Limit, edge: Edge, c: Comparator) -> bool {
    let bare = Bounds {
        lo: None,
        hi: None,
        edge,
    };
    // the report's own word comes first, and nothing is compared then
    if matches!(report_flag_of(flags, None, &bare, c).as_str(), "H" | "L") {
        return false;
    }
    let below = matches!(c, Comparator::Below | Comparator::AtMost);
    let above = matches!(c, Comparator::Above | Comparator::AtLeast);
    if !below && hi.incomparable {
        return true;
    }
    let high_alone = Bounds {
        lo: None,
        hi: hi.number,
        edge,
    };
    let high = report_flag_of(&[], Some(x), &high_alone, c) == "H";
    !high && !above && lo.incomparable
}

/// A point to add to a series: its time, its value as given and as a number, and what the data lists of it
pub(super) struct Reading {
    pub t: String,
    pub value: Value,
    pub x: f64,
    pub point: Vec<Value>,
}

/// One point of a series, with what points are put in order by
struct Point {
    t: String,
    x: f64,
    said: Value,
}

impl Point {
    /// By time, then by value: whole numbers that one float stands for are told apart, as Python does
    fn before(&self, other: &Point) -> Ordering {
        let by_float = || self.x.total_cmp(&other.x);
        self.t
            .cmp(&other.t)
            .then_with(by_float)
            .then_with(|| match (self.whole(), other.whole()) {
                (Some(a), Some(b)) => whole_order(&a, &b),
                _ => Ordering::Equal,
            })
    }

    /// The digits of the value as the point gives it, where it is a whole number
    fn whole(&self) -> Option<Cow<'_, str>> {
        let Value::Array(said) = &self.said else {
            return None;
        };
        match said.get(1) {
            Some(Value::Int(n)) => Some(digits(n)),
            Some(Value::Float(x) | Value::Decimal(x, _)) if x.fract() == 0.0 => {
                Some(written(*x).into())
            }
            _ => None,
        }
    }
}

/// Two whole numbers written out, by what they are worth
fn whole_order(a: &str, b: &str) -> Ordering {
    let parts = |n: &'_ str| match n.strip_prefix('-') {
        Some(digits) => (false, digits.len()),
        None => (true, n.len()),
    };
    let ((a_up, a_len), (b_up, b_len)) = (parts(a), parts(b));
    let size = a_len.cmp(&b_len).then_with(|| a.cmp(b));
    match (a_up, b_up) {
        (true, true) => size,
        (false, false) => size.reverse(),
        (up, _) if up => Ordering::Greater,
        _ => Ordering::Less,
    }
}

struct Series {
    unit: Value,
    /// [`unit_split`] of the unit, once it is asked for
    split: Option<String>,
    base: String,
    vital: bool,
    points: Vec<Point>,
    /// The minute and the value of each point there is
    had: HashSet<(String, String)>,
    texts: Vec<(String, String)>,
    /// How many results each panel gave, by the panel's place among the names
    votes: IndexMap<usize, usize>,
}

/// The series of the tests, in the order their first results came
#[derive(Default)]
pub(super) struct Charts {
    series: IndexMap<String, Series>,
    /// The panels' names
    panels: IndexSet<String>,
}

/// A value as `round(x, 4)` leaves it, written so that equal numbers are written alike
fn rounded(x: &Value) -> String {
    match x {
        Value::Int(n) => digits(n).into_owned(),
        Value::Float(x) | Value::Decimal(x, _) => written(round_to(*x, 4)),
        _ => String::new(),
    }
}

impl Charts {
    fn panel(&mut self, name: &str, b: &mut Budget) -> Result<usize, Stop> {
        if let Some(at) = self.panels.get_index_of(name) {
            return Ok(at);
        }
        b.hold(block(name.len()) + 2 * size_of::<String>())?;
        Ok(self.panels.insert_full(name.to_owned()).0)
    }

    fn entry(
        &mut self,
        name: String,
        unit: Value,
        base: &str,
        vital: bool,
        b: &mut Budget,
    ) -> Result<&mut Series, Stop> {
        if !self.series.contains_key(&name) {
            b.hold(SERIES_BYTES + 2 * block(name.len()) + block(base.len()) + heap(&unit))?;
        }
        Ok(self.series.entry(name).or_insert_with(|| Series {
            unit,
            split: None,
            base: base.to_owned(),
            vital,
            points: Vec::new(),
            had: HashSet::new(),
            texts: Vec::new(),
            votes: IndexMap::new(),
        }))
    }

    /// A vital sign's reading, in the series of its name, where a lab result may have begun it
    pub fn vital(
        &mut self,
        name: &str,
        unit: &str,
        reading: Reading,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let panel = self.panel("Vitals", b)?;
        let series = self.entry(name.to_owned(), text(unit), name, true, b)?;
        *series.votes.entry(panel).or_default() += 1;
        series.add(reading, b)
    }

    /// The series as the data lists them: the most results first, then by name
    pub fn listed(self, a: &Ask, b: &mut Budget) -> Result<Vec<Value>, Stop> {
        let mut by_base: HashMap<&str, usize> = HashMap::new();
        for series in self.series.values() {
            *by_base.entry(&series.base).or_default() += 1;
        }
        // whether more series than one are of each one's base
        let shared: Vec<bool> = self
            .series
            .values()
            .map(|series| by_base.get(series.base.as_str()).is_some_and(|&n| n > 1))
            .collect();
        let mut listed = Vec::new();
        for ((name, mut series), shared) in self.series.into_iter().zip(shared) {
            series.points.sort_by(Point::before);
            let own = a.names.loinc_of(&name).filter(|code| !code.is_empty());
            let loinc = own.or_else(|| a.names.loinc_of(&series.base).filter(|c| !c.is_empty()));
            let mut key = match loinc {
                Some(loinc) => format!("loinc:{loinc}"),
                None => {
                    let kind = if series.vital { "vital" } else { "name" };
                    format!("carespace:{kind}|{}", lower(&series.base))
                }
            };
            if shared {
                key.push('|');
                key.push_str(&py_str(&series.unit));
            }
            // the first of those that came most often
            let mut panel = (None, 0);
            for (&at, &n) in &series.votes {
                if n > panel.1 {
                    panel = (self.panels.get_index(at), n);
                }
            }
            let panel = panel.0.map_or("", String::as_str);
            // the name, the panel's name and the key are written out in each series
            b.hold(2 * block(name.len()) + block(panel.len()) + block(key.len()) + RESULT_BYTES)?;
            let n = series.points.len();
            let mut fields = vec![
                ("name", text(&name)),
                ("unit", series.unit),
                ("panel", text(panel)),
                ("n", number(n)),
            ];
            fields.extend(own.map(|code| ("loinc", text(code))));
            fields.push(("key", Value::Str(key)));
            let points = series.points.into_iter().map(|p| p.said).collect();
            fields.push(("pts", Value::Array(points)));
            let texts = text_results(series.texts)
                .into_iter()
                .map(|(t, said)| Value::Array(vec![Value::Str(t), Value::Str(said)]))
                .collect();
            fields.push(("txt", Value::Array(texts)));
            listed.push((n, name, Value::Object(object(fields))));
        }
        listed.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
        Ok(listed.into_iter().map(|(_, _, series)| series).collect())
    }
}

impl Series {
    /// Adds a point unless one of its minute and value is there
    fn add(&mut self, reading: Reading, b: &mut Budget) -> Result<(), Stop> {
        let had = (first(&reading.t, 16).to_owned(), rounded(&reading.value));
        if self.had.contains(&had) {
            return Ok(());
        }
        let point = Value::Array(reading.point);
        b.hold(heap(&point) + block(reading.t.len()) + block(had.1.len()) + RESULT_BYTES)?;
        self.had.insert(had);
        self.points.push(Point {
            t: reading.t,
            x: reading.x,
            said: point,
        });
        Ok(())
    }
}

/// The results of one day: the time of its first, and the rows of each panel
struct Day {
    first: String,
    panels: IndexMap<usize, Vec<Value>>,
}

/// What the results are read with
pub(super) struct Source<'a> {
    pub panels: Panels<'a>,
    pub rel: &'a Rel,
    pub org: &'a str,
    pub tag: &'a str,
}

/// The value a result gives, its unit with it
fn value_and_unit(result: &Object) -> (Option<&Value>, Option<&Value>) {
    match said(result, "value") {
        Some(Value::Object(value)) => (value.get("value"), said(value, "unit")),
        other => (other, None),
    }
}

/// The results as they are read
struct Results<'s, 'a> {
    source: &'s Source<'s>,
    a: &'a Ask,
    charts: Charts,
    days: IndexMap<String, Day>,
}

/// The results into the series, and into a report for each panel and day and an event for each day
pub(super) fn read(
    results: &[Object],
    source: &Source,
    a: &Ask,
    made: &mut Made,
    b: &mut Budget,
) -> Result<Charts, Stop> {
    let mut reading = Results {
        source,
        a,
        charts: Charts::default(),
        days: IndexMap::new(),
    };
    let mut undated: Vec<&str> = Vec::new();
    let mut unnamed = 0;
    for result in results {
        b.cells(1)?;
        let t = said(result, "observationDateTz").or_else(|| said(result, "observationDate"));
        let t = match t {
            Some(Value::Str(t)) if says_a_date(t) => t,
            _ => {
                b.hold(size_of::<&str>())?;
                undated.push(match result.get("name") {
                    Some(Value::Str(name)) => name,
                    _ => "",
                });
                continue;
            }
        };
        let noted = made.seen.len();
        let dated = ymd(t, Some(&mut made.seen)).and_then(|_| iso(t, Some(&mut made.seen)));
        hold_noted(&made.seen, noted, b)?;
        let Some(time) = dated else {
            continue;
        };
        let Some(name) = said(result, "name") else {
            unnamed += 1;
            continue;
        };
        reading.one(result, name, t, time, b)?;
    }
    said_of(&undated, unnamed, a.edition, made, b)?;
    b.release(undated.len() * size_of::<&str>());
    let Results { charts, days, .. } = reading;
    reports(days, &charts, source, made, b)?;
    Ok(charts)
}

/// One result, as it is read
struct Said<'r> {
    name: &'r Value,
    name_said: &'r str,
    value: Option<&'r Value>,
    /// The value as a number, where it is one
    x: Option<Number>,
    lo: Limit,
    hi: Limit,
    edge: Edge,
    flag: String,
    unit: Value,
    display: Option<&'r Value>,
    panel: &'r str,
}

impl Results<'_, '_> {
    /// What one result that has a name says
    fn said<'r>(
        &self,
        result: &'r Object,
        name: &'r Value,
        b: &mut Budget,
    ) -> Result<Said<'r>, Stop>
    where
        Self: 'r,
    {
        let source = self.source;
        let bad = || unexpected(source.rel);
        let (value, unit) = value_and_unit(result);
        let nothing = Object::default();
        let range = match said(result, "referenceRange") {
            None => &nothing,
            Some(Value::Object(range)) => range,
            Some(_) => return Err(bad()),
        };
        let display = said(result, "referenceRangeDisplay");
        let display_words = words_of(display);
        let (lo, hi) = (range.get("lowerLimit"), range.get("upperLimit"));
        let absent = |v: Option<&Value>| matches!(v, None | Some(Value::Null));
        let (lo, hi) = if absent(lo) && absent(hi) {
            let (lo, hi, _) = range_text(&display_words, DecimalComma::Unknown);
            (Limit::read(lo), Limit::read(hi))
        } else {
            (Limit::of(lo), Limit::of(hi))
        };
        let edge = range_edge(&display_words, lo.number, hi.number, DecimalComma::Unknown);
        // a whole number past every float stops 0.4.2
        if matches!(value, Some(Value::Int(n)) if n.to_f64().is_none()) {
            return Err(bad());
        }
        let x = value.and_then(|v| value_number(v, DecimalComma::Unknown));
        let c = comparator(&words_of(value));
        let printed: Vec<String> = match result.get("interpretationCode") {
            Some(Value::Array(codes)) => codes.iter().map(|code| words_of(Some(code))).collect(),
            code => vec![words_of(code)],
        };
        let printed: Vec<&str> = printed.iter().map(String::as_str).collect();
        if x.is_some_and(|x| stops(&printed, x, &lo, &hi, edge, c)) {
            return Err(bad());
        }
        let bounds = Bounds {
            lo: lo.number,
            hi: hi.number,
            edge,
        };
        let flag = kept_flag_of(&printed, x, &bounds, c);
        let unit = unit
            .or_else(|| said(range, "unit"))
            .cloned()
            .unwrap_or_else(|| text(""));
        let id = panel_id(result.get("labPanelRecordId")).ok_or_else(bad)?;
        let panel = source.panels.0.get(&id).copied().flatten();
        let panel = match panel.filter(|name| truthy(name)) {
            None => UNNAMED_PANEL,
            Some(Value::Str(panel)) => panel,
            Some(_) => return Err(bad()),
        };
        let Value::Str(name_said) = name else {
            return Err(bad());
        };
        // the panel's and the test's words are looked through for each result
        b.cells((panel.len() + name_said.len()) / 64)?;

        Ok(Said {
            name,
            name_said,
            value,
            x,
            lo,
            hi,
            edge,
            flag,
            unit,
            display,
            panel,
        })
    }

    /// One result that has a name and a time, into its day's report and its series
    fn one(
        &mut self,
        result: &Object,
        name: &Value,
        written_at: &str,
        time: String,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let Said {
            name,
            name_said,
            value,
            x,
            lo,
            hi,
            edge,
            flag,
            unit,
            display,
            panel,
        } = self.said(result, name, b)?;
        let (source, a) = (self.source, self.a);
        let (charts, days) = (&mut self.charts, &mut self.days);
        let bad = || unexpected(source.rel);
        let day = first(written_at, 10);
        let panel_at = charts.panel(panel, b)?;
        let row = vec![
            name.clone(),
            value.cloned().unwrap_or(Value::Null),
            unit.clone(),
            display.cloned().unwrap_or_else(|| text("")),
            Value::Str(flag.clone()),
        ];
        let row = Value::Array(row);
        b.hold(heap(&row) + RESULT_BYTES)?;
        if !days.contains_key(day) {
            b.hold(block(day.len()) + block(written_at.len()) + RESULT_BYTES)?;
        }
        let of_day = days.entry(day.to_owned()).or_insert_with(|| Day {
            first: written_at.to_owned(),
            panels: IndexMap::new(),
        });
        of_day.panels.entry(panel_at).or_default().push(row);

        let canon = a.names.series(name_said, "", &[panel], None);
        let canon = strip(&canon);
        let raw = match value {
            None | Some(Value::Null) => String::new(),
            Some(v) => strip(&py_str(v)).to_owned(),
        };
        if x.is_none() && raw.is_empty() {
            return Ok(());
        }
        let mut series_name = canon.to_owned();
        if let Some(held_series) = charts.series.get_mut(canon) {
            // a unit that says something and is no text stops 0.4.2
            let words = |unit: &Value| match unit {
                Value::Str(unit) => Ok(unit.clone()),
                v if truthy(v) => Err(bad()),
                _ => Ok(String::new()),
            };
            let new = words(&unit)?;
            if held_series.split.is_none() {
                let had = words(&held_series.unit)?;
                b.cells(had.len() / 64)?;
                held_series.split = Some(unit_split(&had));
            }
            let apart = held_series.split.as_deref() != Some(unit_split(&new).as_str());
            if apart && (x.is_some() || truthy(&unit) && truthy(&held_series.unit)) {
                // the organisation's name is written again for each such result
                b.cells(source.org.len() / 64)?;
                series_name = format!("{canon} ({})", source.org);
            }
        }
        let series = charts.entry(series_name, unit, canon, false, b)?;
        *series.votes.entry(panel_at).or_default() += 1;
        let Some(x) = x else {
            b.hold(block(time.len()) + block(raw.len()) + RESULT_BYTES)?;
            series.texts.push((time, raw));
            return Ok(());
        };
        // a number given as one is kept as it came
        let as_given = match value {
            Some(given @ (Value::Int(_) | Value::Float(_))) => given.clone(),
            _ => held_as(x),
        };
        b.cells(source.tag.len() / 64)?;
        let mut point = vec![
            text(&time),
            as_given.clone(),
            lo.given,
            hi.given,
            Value::Str(flag),
            Value::Str(value.map(py_str).unwrap_or_default()),
            text(source.tag),
        ];
        if edge != Edge::None {
            point.push(text(edge.sign()));
        }
        let reading = Reading {
            t: time,
            value: as_given,
            x: x.value,
            point,
        };
        series.add(reading, b)
    }
}

/// What is said of the results that were left out
fn said_of(
    undated: &[&str],
    unnamed: usize,
    edition: Edition,
    made: &mut Made,
    b: &mut Budget,
) -> Result<(), Stop> {
    let s = |n: usize| if n == 1 { "" } else { "s" };
    let were = |n: usize| if n == 1 { "was" } else { "were" };
    let n = undated.len();
    if n > 0 {
        // a phone says them by their names, and has copies of them
        let mut names = Vec::new();
        let mut copied = 0;
        if edition == Edition::Phone {
            for name in undated {
                let bytes = block(name.len()) + size_of::<String>();
                b.hold(bytes)?;
                copied += bytes;
                names.push((*name).to_owned());
            }
        }
        let said = format!(
            "{n} lab result{} had no date and {} left out.",
            s(n),
            were(n)
        );
        let left = Left {
            said: Some(said),
            n,
            one: "result has no date",
            many: "results have no date",
            so: CANT_BE_ADDED,
            names: Names::Each(&names),
        };
        made.left.add(edition, &mut made.warnings, left, b)?;
        drop(names);
        b.release(copied);
    }
    let n = unnamed;
    if n > 0 {
        let said = format!(
            "{n} lab result{} had no test name and {} left out.",
            s(n),
            were(n)
        );
        let left = Left {
            said: Some(said),
            n,
            one: "result has no test name",
            many: "results have no test name",
            so: CANT_BE_ADDED,
            names: Names::None,
        };
        made.left.add(edition, &mut made.warnings, left, b)?;
    }
    Ok(())
}

/// A report for each panel of each day, and the day's event over them
fn reports(
    days: IndexMap<String, Day>,
    charts: &Charts,
    source: &Source,
    made: &mut Made,
    b: &mut Budget,
) -> Result<(), Stop> {
    let org = source.org;
    let flagged = |rows: &[Value]| {
        let of_row =
            |row: &&Value| matches!(row, Value::Array(cells) if cells.last().is_some_and(truthy));
        rows.iter().filter(of_row).count()
    };
    let abnormal = |n: usize| if n == 0 { Value::Null } else { number(n) };
    for (day, of_day) in days {
        // the day's first time was read once already
        let Some(time) = iso(&of_day.first, Some(&mut made.seen)) else {
            continue;
        };
        let mut ids = Vec::new();
        let mut names = Vec::new();
        let (mut all, mut all_flagged) = (0, 0);
        for (panel_at, rows) in of_day.panels {
            let panel = charts.panels.get_index(panel_at).map_or("", String::as_str);
            names.push(panel);
            let n = flagged(&rows);
            (all, all_flagged) = (all + rows.len(), all_flagged + n);
            b.cells((panel.len() + org.len()) / 16)?;
            let detail = object(vec![
                ("type", text("result")),
                ("order", text(panel)),
                ("name", text(panel)),
                ("lab", text(org)),
                ("rows", Value::Array(rows)),
                ("report", Value::Array(Vec::new())),
                ("comments", Value::Array(Vec::new())),
            ]);
            let id = made.events.add(
                Event {
                    t: &time,
                    kind: "labitem",
                    title: panel,
                    sub: org,
                    detail: Some(detail),
                    key: format!("carespace:labitem:{day}|{}", lower(strip(panel))),
                    extra: vec![("abn", abnormal(n)), ("hidden", number(1))],
                },
                b,
            )?;
            if let Some(id) = id {
                b.hold(size_of::<Value>())?;
                ids.push(number(id));
            }
        }
        names.sort_unstable();
        let detail = object(vec![("type", text("labday")), ("ids", Value::Array(ids))]);
        made.events.add(
            Event {
                t: &time,
                kind: "lab",
                title: &lab_day_title(all, org),
                sub: &day_sub(&names),
                detail: Some(detail),
                key: format!("carespace:labday:{day}"),
                extra: vec![("abn", abnormal(all_flagged)), ("src", text(source.tag))],
            },
            b,
        )?;
    }
    Ok(())
}
