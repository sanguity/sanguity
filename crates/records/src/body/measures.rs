//! The phone's and watch's measures, and BMI, growth and immunizations, as sections of the visit summary and of share
//! links (`server/measures.py`). Each is offered only when the profile has some of it. Values are in the units of the
//! person making it; only the fields named here leave.
//!
//! The medication log's section goes by schedules, which aren't read here: the caller hands in its doses and what is
//! said of each medication's.

use std::cell::{Cell, OnceCell};
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::number::{format_fixed, round_to};
use pycompat::text::{first, lower};
use pycompat::zone::Zone;

use super::watch::{Watch, timestamp};
use crate::Edition;
use crate::base::money::{self, Number};
use crate::calc::growth::{self, Chart, Key, Sex};
use crate::calc::person::{self, LB_KG, Person};
use crate::calc::targets::{self, Side};
use crate::calc::units;
use crate::error::LogicError;
use crate::snapshot::ctx::{Ctx, Settings, Viewer};
use crate::snapshot::records::{Map, Records};
use crate::watch::ecg;
use crate::watch::glucose::MGDL_PER_MMOL;

/// A section: its id, its name, what a share link shows of it (said on the owner's form) and what the link's page says
pub struct Section {
    pub id: &'static str,
    pub label: &'static str,
    pub shows: &'static str,
    pub short: &'static str,
}

const fn section(
    id: &'static str,
    label: &'static str,
    shows: &'static str,
    short: &'static str,
) -> Section {
    Section {
        id,
        label,
        shows,
        short,
    }
}

pub const SECTIONS: [Section; 11] = [
    section(
        "home_bp",
        "Blood pressure at home",
        "each reading taken at home, sent by a phone app or typed in: the date and time, both pressures, the pulse and the device and app that sent it (or “Typed in”)",
        "Blood pressure readings taken at home.",
    ),
    section(
        "glucose",
        "Blood glucose at home",
        "each day's readings sent by a phone app, a meter's or a continuous monitor's (CGM): the lowest and highest, the average and how many readings there were (a CGM's in how many hours worn), and for CGM days the time in the standard published ranges; and each reading typed in at home, with its time and meal note",
        "Each day's glucose readings at home, and readings typed in.",
    ),
    section(
        "temperature",
        "Body temperature at home",
        "each reading taken at home, sent by a phone app or typed in: the date and time, the temperature and the device and app that sent it (or “Typed in”)",
        "Temperature readings taken at home.",
    ),
    section(
        "oxygen",
        "Blood oxygen at home",
        "the watch's average and lowest reading each day, sent by a phone app; and each reading sent one at a time or typed in at home, with its time and the device and app that sent it (or “Typed in”)",
        "The watch's daily blood oxygen, and single readings at home.",
    ),
    section(
        "respiratory",
        "Respiratory rate from the watch",
        "each day's rate from the watch or phone, in breaths a minute",
        "Each day's breathing rate from the watch or phone.",
    ),
    section(
        "vo2max",
        "Cardio fitness (VO2 max)",
        "each estimate the watch made, with its date",
        "Each cardio fitness estimate from the watch.",
    ),
    section(
        "immunizations",
        "Immunizations",
        "each vaccine the records say was given: the date, the vaccine, the dose and where or by whom",
        "Each vaccine the records say was given.",
    ),
    section(
        "ecg",
        "ECGs and irregular rhythm notifications",
        "the date, what the watch said each recording or notification showed, a recording's average heart rate, and the device that made it; not the traces themselves",
        "What the watch said each ECG or rhythm notification showed. Not the traces.",
    ),
    section(
        "bmi",
        "BMI and growth",
        "each weight with the height in effect on its day and the BMI from them, and where each weight came from (the smart scale, typed in, or a clinic visit and its clinic), and how many of the scale's were left out; for a child, where each measurement falls on the WHO's or the CDC's growth charts",
        "Each weight with its BMI; for a child, where it falls on the growth charts.",
    ),
    section(
        "targets",
        "Your targets for home readings",
        "each target typed in as the care team gave it, who set it and when, and how many readings at home, or days of steps counted by the phone, were above or below it; for a CGM target, the share of the CGM readings in it, below it and above it, over how many days, beside their share in the standard published range",
        "The targets for home readings and how the readings compared.",
    ),
    section(
        "medlog",
        "Medication log",
        "each dose logged as taken, taken late or skipped: the date and time, the medication, its note, and where it came from: “Typed in”, or the app that sent it and the dose taken",
        "Each dose logged as taken, taken late or skipped.",
    ),
];

/// The sections that list everything, not a period
pub const HISTORY: [&str; 1] = ["immunizations"];
/// Rows listed in a visit summary
pub const SUMMARY_MOST: usize = 12;
/// Rows listed on a share link's page
pub const LINK_MOST: usize = 1000;

/// The app of a reading typed in
const TYPED: &str = "Typed in";
const W_OUT_DAYS: i64 = 90;
const W_OUT_SHARE: f64 = 0.12;
const W_OUT_ADULT: i64 = 18;
const W_OUT_WHY: &str = "more than 12% from the median of the weights within 90 days of it";

/// A column: its heading, the kind of its cells and its width in the PDF, none for what is left
#[derive(Clone, PartialEq, Eq)]
pub struct Column {
    pub heading: String,
    pub kind: &'static str,
    pub width: Option<u16>,
}

/// A section, the same for the summary's page and PDF and for a share link's page
#[derive(Clone, PartialEq, Eq)]
pub struct Block {
    pub lead: Vec<String>,
    pub cols: Vec<Column>,
    pub rows: Vec<Vec<String>>,
    /// Rows before any were cut
    pub total: usize,
    pub note: String,
    /// What to say with no rows
    pub empty: &'static str,
    /// Whether it lists everything, not a period
    pub history: bool,
    /// What the rows are
    pub of: &'static str,
    /// The rows whose last cell says there is none
    none: Vec<usize>,
}

fn said(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn whole(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

impl Block {
    pub fn to_value(&self) -> Value {
        let cols = self.cols.iter().map(|c| {
            let width = c.width.map_or(Value::Null, |w| whole(w.into()));
            Value::Array(vec![said(&*c.heading), said(c.kind), width])
        });
        let rows = self
            .rows
            .iter()
            .map(|row| Value::Array(row.iter().map(|cell| said(&**cell)).collect()));
        let mut out = Object::new();
        out.insert(
            "lead",
            Value::Array(self.lead.iter().map(|l| said(&**l)).collect()),
        );
        out.insert("cols", Value::Array(cols.collect()));
        out.insert("rows", Value::Array(rows.collect()));
        out.insert("total", whole(self.total));
        out.insert("note", said(&*self.note));
        out.insert("empty", said(self.empty));
        out.insert("history", Value::Bool(self.history));
        out.insert("of", said(self.of));
        Value::Object(out)
    }

    /// Where something couldn't be read: `said` is what is said with no rows, and stands in place of each cell that
    /// says there is none
    pub fn not_all(&mut self, said: &'static str) {
        self.empty = said;
        for &row in &self.none {
            if let Some(cell) = self.rows.get_mut(row).and_then(|row| row.last_mut()) {
                said.clone_into(cell);
            }
        }
    }
}

/// A block of these columns and rows, with no lead or note
fn block(cols: &[(&str, &'static str, Option<u16>)], rows: Vec<Vec<String>>) -> Block {
    let cols = cols.iter().map(|&(heading, kind, width)| Column {
        heading: heading.to_owned(),
        kind,
        width,
    });
    Block {
        lead: Vec::new(),
        cols: cols.collect(),
        total: rows.len(),
        rows,
        note: String::new(),
        empty: "",
        history: false,
        of: "readings",
        none: Vec::new(),
    }
}

impl Block {
    fn with(
        mut self,
        lead: Vec<String>,
        note: impl Into<String>,
        empty: &'static str,
        most: Option<usize>,
    ) -> Block {
        self.lead = lead.into_iter().filter(|l| !l.is_empty()).collect();
        self.note = note.into();
        self.empty = empty;
        if let Some(most) = most.filter(|&most| most > 0) {
            self.rows.truncate(most);
        }
        self
    }

    fn of(mut self, of: &'static str) -> Block {
        self.of = of;
        self
    }
}

// ---------------------------------------------------------------- values as they are written

fn number(v: &Value) -> Option<f64> {
    match v {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

fn num(v: Option<&Value>) -> Option<f64> {
    v.and_then(number)
}

/// A number to `places`, with no zeros after the point
fn n(v: f64, places: u8) -> String {
    let s = format_fixed(v, places);
    if s.contains('.') {
        s.trim_end_matches('0').trim_end_matches('.').to_owned()
    } else {
        s
    }
}

fn maybe(v: Option<f64>, places: u8) -> String {
    v.map_or_else(String::new, |v| n(v, places))
}

/// A whole number's digits in threes: "1,381"
fn grouped(digits: &str) -> String {
    let (sign, digits) = digits.split_at(digits.len() - digits.trim_start_matches('-').len());
    if !digits.bytes().all(|b| b.is_ascii_digit()) {
        return format!("{sign}{digits}");
    }
    let mut out = String::from(sign);
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

fn thousands(count: usize) -> String {
    grouped(&count.to_string())
}

/// "1,381 readings"
fn counted(count: usize, word: &str) -> String {
    let s = if count == 1 { "" } else { "s" };
    format!("{} {word}{s}", thousands(count))
}

/// The day a time starts with
fn day_of(v: &Value) -> Option<&str> {
    let Value::Str(t) = v else {
        return None;
    };
    let mut at = t.chars();
    let (dash, other) = (at.nth(4)?, at.nth(2)?);
    at.nth(1)?;
    (dash == '-' && other == '-').then(|| first(t, 10))
}

fn text_of(v: Option<&Value>) -> String {
    v.filter(|v| truthy(v)).map_or_else(String::new, py_str)
}

fn source(name: Option<&Value>, app: Option<&Value>) -> String {
    let (name, app) = (text_of(name), text_of(app));
    match (name.is_empty(), app.is_empty()) {
        (false, false) => format!("{name} ({app})"),
        (false, true) => name,
        (true, false) => app,
        (true, true) => "phone".to_owned(),
    }
}

fn row(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn list<'a>(map: &'a Map, key: &str) -> &'a [Value] {
    map.get(key).map_or(&[], row)
}

fn is_typed(v: Option<&Value>) -> bool {
    matches!(v, Some(Value::Str(s)) if s == TYPED)
}

fn mean(values: impl ExactSizeIterator<Item = Number>) -> f64 {
    let count = values.len();
    money::sum_numbers(values) / count as f64
}

/// `(value or 0) * count`: a day's share weighed by its readings
fn weighed(value: Option<Number>, count: i64) -> Number {
    match value {
        Some(Number::Whole(v)) => v
            .checked_mul(count)
            .map_or_else(|| Number::Real(v as f64 * count as f64), Number::Whole),
        Some(Number::Real(x)) if x != 0.0 => Number::Real(x * count as f64),
        _ => Number::Whole(0),
    }
}

fn lowest(values: impl Iterator<Item = f64>) -> f64 {
    values
        .reduce(|a, b| if b < a { b } else { a })
        .unwrap_or_default()
}

fn highest(values: impl Iterator<Item = f64>) -> f64 {
    values
        .reduce(|a, b| if b > a { b } else { a })
        .unwrap_or_default()
}

/// A share of CGM readings
fn percent(v: Option<f64>) -> String {
    match v {
        None => String::new(),
        Some(v) if v > 0.0 && v < 0.05 => "under 0.1%".to_owned(),
        Some(v) if v > 0.0 && v < 9.95 => format!("{}%", n(v, 1)),
        Some(v) => format!("{}%", n(round_to(v, 0), 0)),
    }
}

// ---------------------------------------------------------------- a reading typed in that a phone sent too

/// The minute since 1970 of a time; one with no offset is a wall time in the zone
fn minute(t: &Value, zone: &Zone) -> Option<i64> {
    let mut at = DateTime::parse(&py_str(t).replace('Z', "+00:00"))?;
    if at.offset.is_none() {
        at = zone.instant(&at, false);
    }
    Some(libm::floor(timestamp(&at) / 60.0) as i64)
}

/// A number in the order of its value, to be kept in an ordered map
#[derive(Clone, Copy)]
struct Ordered(f64);

impl Ord for Ordered {
    fn cmp(&self, other: &Ordered) -> Ordering {
        self.0.total_cmp(&other.0)
    }
}

impl PartialOrd for Ordered {
    fn partial_cmp(&self, other: &Ordered) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl PartialEq for Ordered {
    fn eq(&self, other: &Ordered) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}

impl Eq for Ordered {}

/// A reading's first value and second, 0 where it has one only
type Pair = (f64, f64);

/// Marks each typed reading that has a sent one with both values less than `within` from its own. `sent` is sorted by
/// its first values, `typed` is `(values, place)`. One pass over both: the sent ones near in the first value are held
/// by their second, and only the nearest to either side of the typed one's needs a look.
fn also_sent(sent: &[Pair], mut typed: Vec<(Pair, usize)>, within: f64, found: &mut [bool]) {
    typed.sort_by(|a, b| (a.0).0.total_cmp(&(b.0).0));
    let mut near: BTreeMap<Ordered, usize> = BTreeMap::new();
    let (mut from, mut to) = (0, 0);
    for ((x, y), place) in typed {
        while let Some(&(first, second)) = sent.get(to)
            && first - x < within
        {
            *near.entry(Ordered(second)).or_default() += 1;
            to += 1;
        }
        while from < to
            && let Some(&(first, second)) = sent.get(from)
            && first - x <= -within
        {
            let second = Ordered(second);
            if let Some(count) = near.get_mut(&second) {
                *count -= 1;
                if *count == 0 {
                    near.remove(&second);
                }
            }
            from += 1;
        }
        let below = near.range(..Ordered(y)).next_back();
        let above = near.range(Ordered(y)..).next();
        let mut nearest = below.into_iter().chain(above);
        if nearest.any(|(second, _)| (second.0 - y).abs() < within)
            && let Some(found) = found.get_mut(place)
        {
            *found = true;
        }
    }
}

/// The rows less each one typed in that a phone sent too: the same values (one or two), within `within`, within a
/// minute
fn once_typed<'a>(
    rows: Vec<Vec<&'a Value>>,
    values: &[usize],
    app: usize,
    zone: &Zone,
    within: f64,
) -> Vec<Vec<&'a Value>> {
    // a value that is no finite number is near none
    let read = |r: &[&Value]| -> Option<Pair> {
        let mut read = values.iter().map(|&i| {
            let v = r.get(i).and_then(|v| number(v));
            v.filter(|v| v.is_finite())
        });
        let first = read.next()??;
        let second = match read.next() {
            Some(second) => second?,
            None => 0.0,
        };
        Some((first, second))
    };
    let at = |r: &[&Value]| r.first().and_then(|t| minute(t, zone));
    let typed = |r: &[&Value]| is_typed(r.get(app).copied());
    let mut sent: HashMap<i64, Vec<Pair>> = HashMap::new();
    let mut asked: HashMap<i64, Vec<(Pair, usize)>> = HashMap::new();
    for (place, r) in rows.iter().enumerate() {
        let (Some(m), Some(v)) = (at(r), read(r)) else {
            continue;
        };
        if typed(r) {
            for m in [m - 1, m, m + 1] {
                asked.entry(m).or_default().push((v, place));
            }
        } else {
            sent.entry(m).or_default().push(v);
        }
    }
    let mut found = vec![false; rows.len()];
    for (m, asked) in asked {
        if let Some(sent) = sent.get_mut(&m) {
            sent.sort_by(|a, b| a.0.total_cmp(&b.0));
            also_sent(sent, asked, within, &mut found);
        }
    }
    let kept = rows.into_iter().zip(found);
    kept.filter_map(|(r, found)| (!found).then_some(r))
        .collect()
}

// ---------------------------------------------------------------- the smart scale's weights left out

/// How many weights of each rank are in the window: the count below a rank and the weight of a place in it, each in
/// the steps of the ranks' number of digits
struct Window {
    tree: Vec<usize>,
    held: usize,
}

impl Window {
    fn new(ranks: usize) -> Window {
        Window {
            tree: vec![0; ranks + 1],
            held: 0,
        }
    }

    fn change(&mut self, rank: usize, add: bool) {
        let mut i = rank + 1;
        while let Some(slot) = self.tree.get_mut(i) {
            *slot = if add {
                *slot + 1
            } else {
                slot.saturating_sub(1)
            };
            i += i.isolate_lowest_one();
        }
        self.held = if add {
            self.held + 1
        } else {
            self.held.saturating_sub(1)
        };
    }

    /// How many are of a lower rank
    fn below(&self, rank: usize) -> usize {
        let (mut i, mut sum) = (rank, 0);
        while i > 0 {
            sum += self.tree.get(i).copied().unwrap_or_default();
            i &= i - 1;
        }
        sum
    }

    /// The rank of the one at this place, counted from 0 in order
    fn at(&self, place: usize) -> usize {
        let (mut i, mut left) = (0, place + 1);
        let mut step = self.tree.len().next_power_of_two();
        while step > 0 {
            if let Some(&count) = self.tree.get(i + step)
                && count < left
            {
                i += step;
                left -= count;
            }
            step /= 2;
        }
        i
    }
}

fn ordinal(day: &str) -> Option<i64> {
    DateTime::parse(first(day, 10)).map(|t| t.date.ordinal())
}

/// The smart scale's days whose weight is left out: more than 12% from the median of the other weights less than 90
/// days either side, where there are 3 or more, and one not above 0. Never one typed in, nor one taken before 18.
fn scale_left_out<'a>(
    scale: &[(&'a str, f64)],
    clinic: &[(&str, f64)],
    typed: &HashSet<String>,
    born: &str,
) -> HashSet<&'a str> {
    let mut reference: Vec<(i64, f64)> = scale
        .iter()
        .chain(clinic)
        .filter(|(_, v)| *v > 0.0)
        .filter_map(|&(d, v)| Some((ordinal(d)?, v)))
        .collect();
    reference.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.total_cmp(&b.1)));
    let mut weights: Vec<f64> = reference.iter().map(|r| r.1).collect();
    weights.sort_by(f64::total_cmp);
    weights.dedup();
    let rank = |v: f64| weights.partition_point(|w| w.total_cmp(&v).is_lt());
    let mut window = Window::new(weights.len());
    let mut out = HashSet::new();
    let mut days: Vec<(i64, &str, f64)> = scale
        .iter()
        .filter_map(|&(d, v)| Some((ordinal(d)?, d, v)))
        .collect();
    days.sort_by_key(|r| r.0);
    let (mut from, mut to) = (0, 0);
    for (t, d, v) in days {
        if v.is_nan() || v <= 0.0 {
            out.insert(d);
            continue;
        }
        let age = (!born.is_empty())
            .then(|| person::age_on(born, d))
            .flatten();
        if typed.contains(d) || age.is_some_and(|age| age < W_OUT_ADULT) {
            continue;
        }
        while let Some(&(day, w)) = reference.get(to)
            && day < t + W_OUT_DAYS
        {
            window.change(rank(w), true);
            to += 1;
        }
        while from < to
            && let Some(&(day, w)) = reference.get(from)
            && day <= t - W_OUT_DAYS
        {
            window.change(rank(w), false);
            from += 1;
        }
        // the others: the window less this one; of an even count, the upper of the two middles
        let others = window.held.saturating_sub(1);
        if others >= 3 {
            let middle = others >> 1;
            let place = if middle < window.below(rank(v)) {
                middle
            } else {
                middle + 1
            };
            let mid = weights.get(window.at(place)).copied().unwrap_or_default();
            if mid != 0.0 && (v - mid).abs() / mid > W_OUT_SHARE {
                out.insert(d);
            }
        }
    }
    out
}

// ---------------------------------------------------------------- the medication log

/// One dose of the medication log, typed in or sent by a phone, its medication already found
pub struct Dose {
    /// The local wall time it was logged for
    pub at: String,
    /// The name it was logged under
    pub name: String,
    /// "taken", "late" or "skipped"
    pub status: String,
    pub note: String,
    /// "Typed in" or the app that sent it, with the amount taken
    pub from: String,
    /// The key the doses are grouped by: a phone's dose of a medication the records don't list has its name's key
    pub key: Option<String>,
}

/// What is said of one medication's doses in the period: its key and those doses, oldest first
pub type Said<'m> = &'m dyn Fn(Option<&str>, &[&Dose]) -> Result<String, LogicError>;

/// The medication log as the section shows it: every dose shown, oldest first, and the sentence about each
/// medication's doses
#[derive(Clone, Copy)]
pub struct Medlog<'m> {
    pub doses: &'m [Dose],
    pub said: Said<'m>,
}

fn status_said(status: &str) -> &str {
    match status {
        "taken" => "Taken",
        "late" => "Taken late",
        "skipped" => "Skipped",
        other => other,
    }
}

// ---------------------------------------------------------------- what the sections are made from

/// A weight kept on a day: in kg, and where it came from
#[derive(Clone)]
pub struct Weight {
    pub day: String,
    pub kg: f64,
    pub from: String,
}

/// The scale's and typed days kept, and those left out, as sent (lb)
struct Scale<'a> {
    kept: Days<'a>,
    gone: Vec<&'a str>,
}

/// What the sections are made from: the watch summary, the records and the settings of the person making them
pub struct Measures<'a> {
    watch: &'a Map,
    data: Option<&'a Records>,
    settings: &'a Settings,
    ctx: Ctx<'a>,
    /// The zone a time with an offset is said in
    zone: Zone,
    metrics: HashMap<String, &'a Map>,
    person: Person,
    scale: OnceCell<Scale<'a>>,
    medlog: Option<Medlog<'a>>,
    /// Whether something stored was passed over for being no value a section takes
    passed: Cell<bool>,
}

/// A blood pressure reading at home: its time, systolic, diastolic, pulse and device
type Pressure = (String, Number, Number, Option<f64>, String);
/// One oxygen reading: its time, percentage and row
type Single<'a> = (String, Number, Vec<&'a Value>);

/// A day's value of each point of a metric, numbers only
type Days<'a> = Vec<(&'a str, Number)>;

type Keep<'k> = &'k dyn Fn(&str) -> bool;

/// The sections of this watch summary and these records (none where there are none), in the viewer's units. On a
/// server the times are said in the summary's zone; on a phone in the viewer's own, else the phone's.
pub fn of<'a>(
    watch: &'a Watch,
    data: Option<&'a Records>,
    viewer: &Viewer<'a>,
    ctx: &Ctx<'a>,
) -> Measures<'a> {
    static NONE: std::sync::LazyLock<Map> = std::sync::LazyLock::new(Map::new);
    let watch = watch.summary.as_ref().unwrap_or(&NONE);
    let named = |v: &str| (!v.is_empty()).then(|| Zone::named(v)).flatten();
    let zone = match ctx.edition {
        Edition::Server => {
            let held = watch.get("tz").filter(|v| truthy(v)).map(py_str);
            held.as_deref().and_then(named).unwrap_or_else(Zone::utc)
        }
        Edition::Phone => {
            named(viewer.settings.text("dates.timeZone")).unwrap_or_else(|| ctx.zone.clone())
        }
    };
    let metrics: HashMap<String, &'a Map> = list(watch, "metrics")
        .iter()
        .filter_map(|m| match m {
            Value::Object(m) => Some((text_of(m.get("key")), m)),
            _ => None,
        })
        .collect();
    // a metric that says of nothing what it measures is in no section
    let passed = Cell::new(metrics.contains_key(""));
    Measures {
        passed,
        watch,
        data,
        settings: viewer.settings,
        ctx: *ctx,
        zone,
        metrics,
        person: person::of(viewer.settings),
        scale: OnceCell::new(),
        medlog: None,
    }
}

impl<'a> Measures<'a> {
    /// The zone a time with an offset is said in
    pub fn zone(&self) -> &Zone {
        &self.zone
    }

    /// Whether something stored was passed over in what has been made so far
    pub fn passed_over(&self) -> bool {
        self.passed.get()
    }

    /// `holds`, noted where it doesn't
    fn held(&self, holds: bool) -> bool {
        if !holds {
            self.passed.set(true);
        }
        holds
    }

    /// `read`, noted where nothing was
    fn noted<T>(&self, read: Option<T>) -> Option<T> {
        self.held(read.is_some());
        read
    }

    /// Notes the targets and the bounds in them that can't be read
    fn check_targets(&self) {
        let bounds = ["low", "high", "sysLow", "sysHigh", "diaLow", "diaHigh"];
        let bound = |v: Option<&Value>| matches!(v, None | Some(Value::Null)) || num(v).is_some();
        let target = |(id, target): (&str, &Value)| {
            targets::MEASURES.iter().any(|m| m.id == id)
                && match target {
                    Value::Object(t) => bounds.iter().all(|&key| bound(t.get(key))),
                    other => !truthy(other),
                }
        };
        match self.settings.get("person.targets") {
            None | Some(Value::Null) => {}
            Some(Value::Object(own)) => {
                self.held(own.iter().all(|(id, t)| target((id.as_str(), t))));
            }
            Some(_) => self.passed.set(true),
        }
    }

    /// Notes what of the person's heights and of what their growth goes by can't be read
    fn check_person(&self) {
        let list = self.settings.get("person.heights");
        self.held(matches!(list, None | Some(Value::Null | Value::Array(_))));
        for key in ["person.birthDate", "person.sex"] {
            let said = self.settings.get(key);
            self.held(matches!(said, None | Some(Value::Null | Value::Str(_))));
        }
    }

    /// These sections with the medication log's among them
    pub fn with_medlog(mut self, medlog: Medlog<'a>) -> Measures<'a> {
        self.medlog = Some(medlog);
        self
    }

    /// Each medication's line and each dose of the period, newest first
    fn medication_log(
        &self,
        medlog: Medlog<'_>,
        keep: Keep<'_>,
        most: Option<usize>,
    ) -> Result<Block, LogicError> {
        let kept: Vec<&Dose> = medlog
            .doses
            .iter()
            .filter(|d| keep(first(&d.at, 10)))
            .collect();
        let mut by: IndexMap<Option<&str>, Vec<&Dose>> = IndexMap::new();
        for &dose in &kept {
            by.entry(dose.key.as_deref()).or_default().push(dose);
        }
        // a medication is named as the records name it now, else as it was last logged
        let listed = self.data.and_then(|d| d.rest.get("medications"));
        let names: HashMap<Option<&str>, &Value> = listed
            .map_or(&[][..], row)
            .iter()
            .filter_map(|m| match m {
                Value::Object(m) => {
                    let key = match m.get("key") {
                        Some(Value::Str(key)) => Some(key.as_str()),
                        _ => None,
                    };
                    Some((key, m.get("name")?))
                }
                _ => None,
            })
            .collect();
        let mut named: Vec<(String, Option<&str>, &[&Dose])> = by
            .iter()
            .map(|(&key, doses)| {
                let name = match names.get(&key).filter(|n| truthy(n)) {
                    Some(name) => py_str(name),
                    None => doses.last().map_or_else(String::new, |d| d.name.clone()),
                };
                (name, key, doses.as_slice())
            })
            .collect();
        named.sort_by_cached_key(|n| lower(&n.0));
        let lead = named
            .into_iter()
            .map(|(name, key, doses)| Ok(format!("{name}: {}", (medlog.said)(key, doses)?)))
            .collect::<Result<Vec<String>, LogicError>>()?;
        let rows = kept
            .iter()
            .rev()
            .map(|d| {
                vec![
                    d.at.clone(),
                    first(&d.name, 200).to_owned(),
                    status_said(&d.status).to_owned(),
                    d.note.clone(),
                    d.from.clone(),
                ]
            })
            .collect();
        let cols = [
            ("Date and time", "time", Some(110)),
            ("Medication", "text", Some(150)),
            ("What happened", "text", Some(80)),
            ("Note", "text", Some(150)),
            ("From", "text", None),
        ];
        let block = block(&cols, rows)
            .with(
                lead,
                "As logged, typed in or in Apple Health's Medications: what the person said happened, nothing more.",
                "No doses logged in this period.",
                most,
            )
            .of("doses");
        Ok(block)
    }

    /// Whether the person's unit of `what` is this one
    fn unit(&self, what: &str, is: &str) -> bool {
        match self.settings.get("units") {
            Some(Value::Object(units)) => {
                matches!(units.get(what), Some(Value::Str(u)) if u == is)
            }
            _ => false,
        }
    }

    fn metric(&self, key: &str) -> Option<&'a Map> {
        self.metrics.get(key).copied()
    }

    /// A daily metric's days with their numbers, in order
    fn points(&self, key: &str) -> Days<'a> {
        let Some(metric) = self.metric(key) else {
            return Vec::new();
        };
        let read = |p: &'a Value| {
            let [day, value] = row(p) else {
                return None;
            };
            day_of(day)?;
            let Value::Str(day) = day else {
                return None;
            };
            Some((day.as_str(), Number::of(value)?))
        };
        list(metric, "pts")
            .iter()
            .filter_map(|p| self.noted(read(p)))
            .collect()
    }

    fn by_day(&self, key: &str) -> HashMap<&'a str, Number> {
        self.points(key).into_iter().collect()
    }

    /// A reading's time as the wall time it was taken, YYYY-MM-DDTHH:MM: an instant in the zone, a time with no offset
    /// as it is
    fn local(&self, t: &Value) -> Option<String> {
        let mut at = DateTime::parse(&py_str(t).replace('Z', "+00:00"))?;
        if at.offset.is_some() {
            at = self.zone.local(&at)?;
        }
        Some(format!(
            "{}T{:02}:{:02}",
            at.date.isoformat(),
            at.hour,
            at.minute
        ))
    }

    /// A readings list's rows, padded to the app's place
    fn rows(&self, readings: &str, app: usize) -> Vec<Vec<&'a Value>> {
        const NONE: &Value = &Value::Null;
        list(self.watch, readings)
            .iter()
            .map(row)
            .filter(|r| self.held(r.len() >= 2))
            .map(|r| {
                let mut r: Vec<&Value> = r.iter().collect();
                r.resize(r.len().max(app + 1), NONE);
                r
            })
            .collect()
    }

    /// The readings of a list in the period with their wall times, newest first, one typed in that a phone sent too
    /// counted once
    fn home(
        &self,
        rows: Vec<Vec<&'a Value>>,
        keep: Keep<'_>,
        values: &[usize],
        app: usize,
        within: f64,
    ) -> Vec<(String, Vec<&'a Value>)> {
        let mut out: Vec<(String, Vec<&Value>)> = once_typed(rows, values, app, &self.zone, within)
            .into_iter()
            .filter_map(|r| {
                let t = self.noted(r.first().and_then(|t| self.local(t)))?;
                keep(first(&t, 10)).then_some((t, r))
            })
            .collect();
        out.sort_by(|a, b| b.0.cmp(&a.0));
        out
    }

    fn list_home(
        &self,
        readings: &str,
        keep: Keep<'_>,
        values: &[usize],
        app: usize,
    ) -> Vec<(String, Vec<&'a Value>)> {
        self.home(self.rows(readings, app), keep, values, app, 0.05)
    }

    /// Systolic, diastolic, pulse and device of each reading at home in the period, newest first
    fn pressures(&self, keep: Keep<'_>) -> Vec<Pressure> {
        let readings = self.list_home("bp_readings", keep, &[1, 2], 5);
        let read = readings.into_iter().filter_map(|(t, r)| {
            let at = |i: usize| r.get(i).copied();
            let pair = |i| at(i).and_then(Number::of);
            let (sys, dia) = self.noted(pair(1).zip(pair(2)))?;
            Some((t, sys, dia, num(at(3)), source(at(4), at(5))))
        });
        read.collect()
    }

    fn home_bp(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let readings = self.pressures(keep);
        let mut lead = Vec::new();
        if !readings.is_empty() {
            lead.push(format!(
                "{} · average {}/{} mmHg · highest systolic {}, highest diastolic {}",
                counted(readings.len(), "reading"),
                n(mean(readings.iter().map(|r| r.1)), 0),
                n(mean(readings.iter().map(|r| r.2)), 0),
                n(highest(readings.iter().map(|r| r.1.real())), 0),
                n(highest(readings.iter().map(|r| r.2.real())), 0),
            ));
        }
        let rows = readings
            .into_iter()
            .map(|(t, sys, dia, pulse, from)| {
                let pressure = format!("{}/{}", n(sys.real(), 0), n(dia.real(), 0));
                vec![t, pressure, maybe(pulse, 0), from]
            })
            .collect();
        let cols = [
            ("Date and time", "time", Some(110)),
            ("Systolic/diastolic (mmHg)", "text", Some(130)),
            ("Pulse (bpm)", "text", Some(70)),
            ("Device", "text", None),
        ];
        block(&cols, rows).with(
            lead,
            "Taken at home, sent by a phone app or typed in, as the device measured them. Readings taken at visits are in the records.",
            "No readings at home in this period.",
            most,
        )
    }

    /// Each temperature at home in the period with its time, in °C, newest first
    fn temperatures(&self, keep: Keep<'_>) -> Vec<(String, Number, String)> {
        let readings = self.list_home("temp_readings", keep, &[1], 3);
        let read = readings.into_iter().filter_map(|(t, r)| {
            let at = |i: usize| r.get(i).copied();
            let v = self.noted(at(1).and_then(Number::of))?;
            Some((t, v, source(at(2), at(3))))
        });
        read.collect()
    }

    fn temperature(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let f = self.unit("temperature", "F");
        let unit = if f { "°F" } else { "°C" };
        let mut readings = self.temperatures(keep);
        if f {
            for r in &mut readings {
                r.1 = Number::Real(r.1.real() * 9.0 / 5.0 + 32.0);
            }
        }
        let mut lead = Vec::new();
        if !readings.is_empty() {
            lead.push(format!(
                "{} · average {} {unit} · highest {} {unit}",
                counted(readings.len(), "reading"),
                n(mean(readings.iter().map(|r| r.1)), 1),
                n(highest(readings.iter().map(|r| r.1.real())), 1),
            ));
        }
        let rows = readings
            .into_iter()
            .map(|(t, v, from)| vec![t, n(v.real(), 1), from])
            .collect();
        let heading = format!("Temperature ({unit})");
        let cols = [
            ("Date and time", "time", Some(110)),
            (heading.as_str(), "text", Some(110)),
            ("Device", "text", None),
        ];
        block(&cols, rows).with(
            lead,
            "Taken at home, sent by a phone app or typed in, as the thermometer measured them.",
            "No readings at home in this period.",
            most,
        )
    }

    /// Blood oxygen's readings one at a time in the period
    fn single_oxygen(&self, keep: Keep<'_>) -> Vec<Single<'a>> {
        let readings = self.list_home("spo2_readings", keep, &[1], 3);
        let read = readings.into_iter().filter_map(|(t, r)| {
            let v = self.noted(r.get(1).copied().and_then(Number::of))?;
            Some((t, v, r))
        });
        read.collect()
    }

    fn oxygen(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let low = self.by_day("spo2_min");
        let mut days: Vec<(&str, Number, Option<Number>)> = self
            .points("spo2_avg")
            .into_iter()
            .filter(|(d, _)| keep(d))
            .map(|(d, v)| (d, v, low.get(d).copied()))
            .collect();
        days.reverse();
        let mut lead = Vec::new();
        if !days.is_empty() {
            let lows: Vec<f64> = days.iter().filter_map(|d| d.2.map(Number::real)).collect();
            let mut said = format!(
                "{} · average {}%",
                counted(days.len(), "day"),
                n(mean(days.iter().map(|d| d.1)), 1)
            );
            if !lows.is_empty() {
                said = format!("{said} · lowest {}%", n(lowest(lows.into_iter()), 1));
            }
            lead.push(said);
        }
        let note = "The watch's readings through each day (SpO2), as it measured them, sent by a phone app.";
        let empty = "No blood oxygen in this period.";
        let ones = self.single_oxygen(keep);
        if ones.is_empty() {
            let rows = days
                .into_iter()
                .map(|(d, v, low)| {
                    let low = maybe(low.map(Number::real), 1);
                    vec![d.to_owned(), n(v.real(), 1), low]
                })
                .collect();
            let cols = [
                ("Date", "day", Some(90)),
                ("Average (%)", "text", Some(90)),
                ("Lowest (%)", "text", None),
            ];
            return block(&cols, rows).with(lead, note, empty, most).of("days");
        }
        let typed = ones.iter().all(|(_, _, r)| is_typed(r.get(3).copied()));
        let mut said = format!(
            "{} {} · average {}%",
            counted(ones.len(), "reading"),
            if typed { "typed in" } else { "one at a time" },
            n(mean(ones.iter().map(|r| r.1)), 1)
        );
        if ones.len() > 1 {
            said = format!(
                "{said} · lowest {}%",
                n(lowest(ones.iter().map(|r| r.1.real())), 1)
            );
        }
        lead.push(said);
        let of = if days.is_empty() {
            "readings"
        } else {
            "days and readings"
        };
        // newest first; a day's average above that day's readings
        let mut rows: Vec<(String, Vec<String>)> = days
            .into_iter()
            .map(|(d, v, low)| {
                let cells = vec![
                    d.to_owned(),
                    "Watch, the day's average".to_owned(),
                    n(v.real(), 1),
                    maybe(low.map(Number::real), 1),
                ];
                (format!("{d}T~"), cells)
            })
            .collect();
        rows.extend(ones.into_iter().map(|(t, v, r)| {
            let from = source(r.get(2).copied(), r.get(3).copied());
            let cells = vec![
                first(&t, 10).to_owned(),
                format!("{from}, {}", t.get(11..16).unwrap_or_default()),
                n(v.real(), 1),
                String::new(),
            ];
            (t, cells)
        }));
        rows.sort_by(|a, b| b.0.cmp(&a.0));
        let cols = [
            ("Date", "day", Some(90)),
            ("Readings", "text", Some(150)),
            ("SpO2 (%)", "text", Some(80)),
            ("Lowest (%)", "text", None),
        ];
        let rows = rows.into_iter().map(|(_, cells)| cells).collect();
        let note = "Sent by a phone app (the watch's readings through each day, as it measured them) or typed in at home, one reading at a time.";
        block(&cols, rows).with(lead, note, empty, most).of(of)
    }

    /// A measure the watch gives one of a day
    fn daily(
        &self,
        key: &str,
        what: &str,
        note: &str,
        keep: Keep<'_>,
        most: Option<usize>,
    ) -> Block {
        let unit = self
            .metric(key)
            .map_or_else(String::new, |m| text_of(m.get("unit")));
        let unit = units::said(&unit);
        let mut days: Days<'_> = self
            .points(key)
            .into_iter()
            .filter(|(d, _)| keep(d))
            .collect();
        days.reverse();
        let mut lead = Vec::new();
        if !days.is_empty() {
            let mut said = format!(
                "{} · average {} {unit}",
                counted(days.len(), "day"),
                n(mean(days.iter().map(|d| d.1)), 1)
            );
            if days.len() > 1 {
                said = format!(
                    "{said} · lowest {}, highest {}",
                    n(lowest(days.iter().map(|d| d.1.real())), 1),
                    n(highest(days.iter().map(|d| d.1.real())), 1)
                );
            }
            lead.push(said);
        }
        let rows = days
            .into_iter()
            .map(|(d, v)| vec![d.to_owned(), n(v.real(), 1)])
            .collect();
        let heading = if unit.is_empty() {
            what.to_owned()
        } else {
            format!("{what} ({unit})")
        };
        let cols = [("Date", "day", Some(90)), (heading.as_str(), "text", None)];
        block(&cols, rows)
            .with(lead, note, "None from the watch in this period.", most)
            .of("days")
    }

    /// A meter's readings in the period, the phone's and those typed in, newest first
    fn meter(&self, keep: Keep<'_>, mmol: bool) -> Vec<(String, Vec<&'a Value>)> {
        const NONE: &Value = &Value::Null;
        static PHONE: std::sync::LazyLock<Value> =
            std::sync::LazyLock::new(|| Value::Str("phone".to_owned()));
        let points = self
            .metric("glucose_meter")
            .map_or(&[][..], |m| list(m, "pts"));
        let read = |p: &'a Value| {
            let [when, v] = row(p) else {
                return None;
            };
            day_of(when)?;
            number(v)?;
            Some(vec![when, v, NONE, &*PHONE])
        };
        let mut rows: Vec<Vec<&Value>> =
            points.iter().filter_map(|p| self.noted(read(p))).collect();
        let typed = self.rows("glucose_readings", 4);
        rows.extend(
            typed
                .into_iter()
                .filter(|r| self.held(num(r.get(1).copied()).is_some())),
        );
        let within = if mmol { 0.05 * MGDL_PER_MMOL } else { 0.5 };
        self.home(rows, keep, &[1], 3, within)
    }

    fn glucose(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let mmol = self.unit("lab", "si");
        let unit = if mmol { "mmol/L" } else { "mg/dL" };
        let value = |v: Option<f64>| match v {
            None => String::new(),
            Some(v) if mmol => n(v / MGDL_PER_MMOL, 1),
            Some(v) => n(v, 0),
        };
        let (s0, s1, s2) = if mmol {
            ("3.0", "3.9", "10.0")
        } else {
            ("54", "70", "180")
        };
        let column = |key: &str| self.by_day(&format!("glucose_{key}"));
        let (average, least, greatest) = (column("avg"), column("min"), column("max"));
        let (count, hours) = (column("n"), column("hours"));
        let (lt54, lt70) = (column("lt54"), column("lt70"));
        let (inside, gt180) = (column("in"), column("gt180"));
        let readings_of = |d: &str| count.get(d).map_or(0, |v| v.real().trunc() as i64);
        let shown = |v: Option<Number>| value(v.map(Number::real));

        let mut meter: BTreeMap<String, Vec<Number>> = BTreeMap::new();
        let mut ones: Vec<(String, Number, &str)> = Vec::new();
        for (t, r) in self.meter(keep, mmol) {
            let Some(v) = r.get(1).copied().and_then(Number::of) else {
                continue;
            };
            if is_typed(r.get(3).copied()) {
                let meal = match r.get(4).copied() {
                    Some(Value::Str(m)) if m == "before" => "before a meal",
                    Some(Value::Str(m)) if m == "after" => "after a meal",
                    Some(Value::Str(m)) if m == "other" => "other",
                    _ => "",
                };
                ones.push((t, v, meal));
            } else {
                meter.entry(first(&t, 10).to_owned()).or_default().push(v);
            }
        }
        let mut cgm: Vec<&str> = average.keys().copied().filter(|d| keep(d)).collect();
        cgm.sort_unstable();
        let mut typed: HashMap<&str, Vec<&(String, Number, &str)>> = HashMap::new();
        for one in &ones {
            typed.entry(first(&one.0, 10)).or_default().push(one);
        }
        let mut days: BTreeSet<&str> = cgm.iter().copied().collect();
        days.extend(meter.keys().map(String::as_str));
        days.extend(typed.keys().copied());
        let mut rows = Vec::new();
        for &d in days.iter().rev() {
            if let Some(&avg) = average.get(d)
                && keep(d)
            {
                let of = readings_of(d);
                let mut readings = format!("CGM: {}", grouped(&of.to_string()));
                if let Some(&h) = hours.get(d) {
                    readings = format!("{readings} in {} h", n(h.real(), 1));
                }
                rows.push(vec![
                    d.to_owned(),
                    readings,
                    format!(
                        "{}–{}",
                        shown(least.get(d).copied()),
                        shown(greatest.get(d).copied())
                    ),
                    shown(Some(avg)),
                    percent(inside.get(d).map(|v| v.real())),
                    percent(lt70.get(d).map(|v| v.real())),
                    percent(lt54.get(d).map(|v| v.real())),
                    percent(gt180.get(d).map(|v| v.real())),
                ]);
            }
            let blank = || [String::new(), String::new(), String::new(), String::new()];
            if let Some(vs) = meter.get(d) {
                let reals = vs.iter().map(|v| v.real());
                let (low, high) = (lowest(reals.clone()), highest(reals));
                let span = if vs.len() > 1 {
                    format!("{}–{}", value(Some(low)), value(Some(high)))
                } else {
                    shown(vs.first().copied())
                };
                let mut cells = vec![
                    d.to_owned(),
                    format!("Meter: {}", thousands(vs.len())),
                    span,
                    value(Some(mean(vs.iter().copied()))),
                ];
                cells.extend(blank());
                rows.push(cells);
            }
            // each typed in, newest first, with its meal note
            for (t, v, meal) in typed.get(d).into_iter().flatten().copied() {
                let mut readings = format!("Typed in, {}", t.get(11..16).unwrap_or_default());
                if !meal.is_empty() {
                    readings = format!("{readings}, {meal}");
                }
                let mut cells = vec![d.to_owned(), readings, shown(Some(*v)), shown(Some(*v))];
                cells.extend(blank());
                rows.push(cells);
            }
        }
        let mut lead = Vec::new();
        if !cgm.is_empty() {
            // the period's CGM days together, each day weighed by its readings
            let total: i64 = cgm
                .iter()
                .map(|d| readings_of(d))
                .fold(0, i64::saturating_add);
            let share = |column: &HashMap<&str, Number>| {
                (total != 0).then(|| {
                    let each = cgm
                        .iter()
                        .map(|d| weighed(column.get(d).copied(), readings_of(d)));
                    money::sum_numbers(each) / total as f64
                })
            };
            let all = if total != 0 {
                value(share(&average))
            } else {
                String::new()
            };
            lead.push(format!(
                "{} · average {all} {unit} · time in the standard ranges: {} {s1}–{s2}, {} below {s1} ({} below {s0}), {} above {s2}",
                counted(cgm.len(), "CGM day"),
                percent(share(&inside)),
                percent(share(&lt70)),
                percent(share(&lt54)),
                percent(share(&gt180)),
            ));
        }
        if !meter.is_empty() || !ones.is_empty() {
            let vs: Vec<Number> = meter
                .values()
                .flatten()
                .copied()
                .chain(ones.iter().map(|o| o.1))
                .collect();
            let k = ones.len();
            let typed = if k == vs.len() {
                " typed in".to_owned()
            } else if k != 0 {
                format!(" ({k} typed in)")
            } else {
                String::new()
            };
            lead.push(format!(
                "{}{typed} · average {} {unit} · lowest {}, highest {}",
                counted(vs.len(), "meter reading"),
                value(Some(mean(vs.iter().copied()))),
                value(Some(lowest(vs.iter().map(|v| v.real())))),
                value(Some(highest(vs.iter().map(|v| v.real())))),
            ));
        }
        let note =
            "Sent by a phone app or typed in at home, as the meter or monitor measured them.";
        // a CGM's or a meter's day a row, a typed reading a row of its own
        let of = if cgm.is_empty() && meter.is_empty() {
            "readings"
        } else if !ones.is_empty() || !cgm.is_empty() && !meter.is_empty() {
            "days and readings"
        } else {
            "days"
        };
        let empty = "No glucose in this period.";
        let low_high = format!("Low–high ({unit})");
        if cgm.is_empty() {
            for cells in &mut rows {
                cells.truncate(4);
            }
            let average = format!("Average ({unit})");
            let cols = [
                ("Date", "day", Some(60)),
                ("Readings", "text", Some(180)),
                (low_high.as_str(), "text", Some(100)),
                (average.as_str(), "text", None),
            ];
            let note = note.replace("meter or monitor", "meter (finger-stick)");
            return block(&cols, rows).with(lead, note, empty, most).of(of);
        }
        let (range, below, lower, above) = (
            format!("{s1}–{s2}"),
            format!("Below {s1}"),
            format!("Below {s0}"),
            format!("Above {s2}"),
        );
        let cols = [
            ("Date", "day", Some(60)),
            ("Readings", "text", Some(86)),
            (low_high.as_str(), "text", Some(86)),
            ("Average", "text", Some(46)),
            (range.as_str(), "text", Some(56)),
            (below.as_str(), "text", Some(56)),
            (lower.as_str(), "text", Some(56)),
            (above.as_str(), "text", None),
        ];
        let standard = format!(
            "Time in ranges: the share of the day's CGM readings in the standard published ranges for CGM ({range} {unit}, with below {s1} and below {s0} counted apart; the international consensus of 2019). Not advice, and not anyone's own targets."
        );
        block(&cols, rows)
            .with(lead, format!("{standard} {note}"), empty, most)
            .of(of)
    }

    /// The records' vaccines that aren't hidden
    fn vaccines(&self) -> impl Iterator<Item = &'a crate::snapshot::records::Event> {
        let events = self.data.map_or(&[][..], |d| d.events.as_slice());
        events
            .iter()
            .filter(|e| &*e.kind == "immunization" && !e.rest.get("hidden").is_some_and(truthy))
    }

    fn immunizations(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let mut rows = Vec::new();
        for event in self.vaccines() {
            let t = Value::Str(event.t.as_deref().unwrap_or_default().to_owned());
            let Some(day) = self.noted(day_of(&t)).filter(|d| keep(d)) else {
                continue;
            };
            let detail = self.data.and_then(|d| d.details.get(&event.id.to_string()));
            let detail = match detail {
                Some(Value::Object(detail)) => Some(detail),
                _ => None,
            };
            let said = |key: &str| text_of(detail.and_then(|d| d.get(key)));
            let mut by = said("where");
            if by.is_empty() {
                by = said("performer");
            }
            let title = event.title.as_deref().filter(|t| !t.is_empty());
            rows.push(vec![
                day.to_owned(),
                first(title.unwrap_or("Immunization"), 200).to_owned(),
                first(&said("dose"), 60).to_owned(),
                first(&by, 200).to_owned(),
            ]);
        }
        rows.sort_by(|a, b| b.first().cmp(&a.first()));
        let cols = [
            ("Date", "day", Some(80)),
            ("Vaccine", "text", Some(220)),
            ("Dose", "text", Some(60)),
            ("Where or by whom", "text", None),
        ];
        let mut out = block(&cols, rows)
            .with(
                Vec::new(),
                "As the records say them.",
                "No immunizations in the records.",
                most,
            )
            .of("vaccines");
        out.history = true;
        out
    }

    /// The ECGs and irregular rhythm notifications as a share says them: the day, what the device said and never the
    /// samples, newest first
    fn recordings(&self, keep: Keep<'_>) -> Vec<Vec<String>> {
        let mut out = Vec::new();
        for e in list(self.watch, "ecg") {
            let Value::Object(e) = e else {
                continue;
            };
            let started = e
                .get("start")
                .and_then(|s| match s {
                    Value::Str(s) => ecg::when(s),
                    _ => None,
                })
                .and_then(|t| self.zone.local(&t));
            let Some(day) = self.noted(started).map(|t| t.date.isoformat()) else {
                continue;
            };
            if !keep(&day) {
                continue;
            }
            let recording = matches!(e.get("type"), Some(Value::Str(t)) if t == "ecg");
            let found = text_of(e.get("classification"));
            let title = match (recording, found.is_empty()) {
                (true, false) => format!("ECG: {found}"),
                (true, true) => "ECG".to_owned(),
                (false, _) => "Irregular rhythm notification".to_owned(),
            };
            let rate = e
                .get("avg_hr")
                .filter(|v| recording && !matches!(v, Value::Null));
            let rate = rate.map(|v| format!("{} bpm average", py_str(v)));
            let device = Some(text_of(e.get("device"))).filter(|d| !d.is_empty());
            let text: Vec<String> = rate.into_iter().chain(device).collect();
            out.push(vec![day, title, text.join(" · ")]);
        }
        out.sort_by(|a, b| b.first().cmp(&a.first()));
        out
    }

    fn ecg(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let cols = [
            ("Date", "day", Some(80)),
            ("What the watch said", "text", Some(220)),
            ("Details", "text", None),
        ];
        block(&cols, self.recordings(keep))
            .with(
                Vec::new(),
                "As the watch classified each one; the traces themselves aren't included.",
                "No ECGs or irregular rhythm notifications in this period.",
                most,
            )
            .of("ECGs and notifications")
    }

    /// The weight series' days typed in
    fn typed_days(&self) -> HashSet<String> {
        let typed = self.metric("weight").map_or(&[][..], |m| list(m, "typed"));
        typed.iter().map(py_str).collect()
    }

    /// The clinic visits' weights above 0: day, lb and clinic
    fn clinic(&self) -> Vec<(&'a str, f64, Option<&'a Value>)> {
        let held = self.data.and_then(|d| d.rest.get("clinicWeights"));
        let read = |w: &'a Value| {
            let w = row(w);
            let (day, lb) = (w.first()?, number(w.get(1)?)?);
            day_of(day)?;
            let Value::Str(day) = day else {
                return None;
            };
            Some((first(day, 10), lb, w.get(2)))
        };
        held.map_or(&[][..], row)
            .iter()
            .filter_map(|w| self.noted(read(w)))
            // a weight not above 0 is none by rule: nothing of it is unread
            .filter(|&(_, lb, _)| lb > 0.0)
            .collect()
    }

    fn scale(&self) -> &Scale<'a> {
        self.scale.get_or_init(|| {
            let clinic: Vec<(&str, f64)> =
                self.clinic().into_iter().map(|(d, v, _)| (d, v)).collect();
            let points = self.points("weight");
            let reals: Vec<(&str, f64)> = points.iter().map(|&(d, v)| (d, v.real())).collect();
            let gone = scale_left_out(&reals, &clinic, &self.typed_days(), &self.person.birth_date);
            let (left, kept) = points
                .into_iter()
                .partition::<Vec<_>, _>(|p| gone.contains(p.0));
            Scale {
                kept,
                gone: left.into_iter().map(|p| p.0).collect(),
            }
        })
    }

    /// "1 weight from the smart scale left out: …" for the period's, or ""
    fn left_out(&self, keep: Keep<'_>) -> String {
        match self.scale().gone.iter().filter(|d| keep(d)).count() {
            0 => String::new(),
            1 => format!("1 weight from the smart scale left out: {W_OUT_WHY}."),
            many => format!(
                "{} weights from the smart scale left out: each {W_OUT_WHY}.",
                thousands(many)
            ),
        }
    }

    /// The factor to kg of the weight series' unit
    fn to_kg(&self) -> f64 {
        let unit = self
            .metric("weight")
            .map_or_else(String::new, |m| text_of(m.get("unit")));
        if unit.is_empty() || unit == "lb" {
            LB_KG
        } else {
            1.0
        }
    }

    /// Each day's weight in kg, oldest first: the scale's and those typed in, less the scale's left out, and the
    /// clinic visits' on other days
    pub fn weights(&self) -> Vec<Weight> {
        let (typed, kg) = (self.typed_days(), self.to_kg());
        let mut out: BTreeMap<&str, (f64, String)> = BTreeMap::new();
        for &(d, v) in &self.scale().kept {
            let from = if typed.contains(d) {
                "typed in"
            } else {
                "smart scale"
            };
            out.insert(d, (v.real() * kg, from.to_owned()));
        }
        for (day, lb, clinic) in self.clinic() {
            out.entry(day).or_insert_with(|| {
                let from = match clinic.filter(|c| truthy(c)) {
                    Some(c) => format!("clinic visit ({})", py_str(c)),
                    None => "clinic visit".to_owned(),
                };
                (lb * LB_KG, from)
            });
        }
        out.into_iter()
            .map(|(day, (kg, from))| Weight {
                day: day.to_owned(),
                kg,
                from,
            })
            .collect()
    }

    /// The heights entered, each day's first, by day: `(day, cm)`
    fn heights(&self) -> Vec<(&str, f64)> {
        fn read(h: &Value) -> Option<(&str, f64)> {
            let Value::Object(h) = h else {
                return None;
            };
            let Some(Value::Str(date)) = h.get("date") else {
                return None;
            };
            Some((date.as_str(), num(h.get("cm"))?))
        }
        let heights = self.person.heights.iter();
        heights.filter_map(|h| self.noted(read(h))).collect()
    }

    /// The age on a day for growth charts and where the measurement falls on them, "" without the tables
    fn percentile(&self, key: Key, day: &str, x: f64) -> Option<(growth::Age, String)> {
        let sex = Sex::of(&self.person.sex)?;
        let age = growth::age(day, &self.person)?;
        let said = self
            .ctx
            .shelf
            .growth
            .as_ref()
            .and_then(|tables| growth::percentile(tables, key, sex, age.days as f64, x));
        Some((age, said.map_or_else(String::new, growth::said)))
    }

    fn bmi(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        let kg_shown = self.unit("weight", "kg");
        let weight = |kg: f64| {
            if kg_shown {
                format!("{} kg", n(kg, 1))
            } else {
                format!("{} lb", n(kg / LB_KG, 1))
            }
        };
        let tall = if self.unit("height", "ftin") {
            "ftin"
        } else {
            "cm"
        };
        let chart = |age: growth::Age| growth::chart(age.days as f64);
        self.check_person();
        let heights = self.heights();
        // by day, a day's first kept, to find the one in effect without reading them all
        let mut dated = heights.clone();
        dated.sort_by_key(|h| h.0);
        dated.dedup_by(|a, b| a.0 == b.0);
        let in_effect = |day: &str| {
            let after = dated.partition_point(|h| h.0 <= first(day, 10));
            after.checked_sub(1).and_then(|at| dated.get(at)).copied()
        };
        let birth = &self.person.birth_date;
        let mut rows = Vec::new();
        let mut child = false;
        for w in self.weights() {
            let d = w.day.as_str();
            if !keep(d) {
                continue;
            }
            let age = (!birth.is_empty())
                .then(|| person::age_on(birth, d))
                .flatten();
            if let Some((a, p)) = self.percentile(Key::Weight, d, w.kg) {
                child = true;
                let from = format!("{}; {} chart", w.from, chart(a).said());
                rows.push(vec![
                    d.to_owned(),
                    "Weight".to_owned(),
                    weight(w.kg),
                    p,
                    from,
                ]);
            }
            let Some((dated, cm)) = in_effect(d) else {
                continue;
            };
            if age.is_some_and(|age| age < 2) {
                continue;
            }
            // a child grows: a height from months before isn't theirs now
            let days = |d: &str| Date::parse(first(d, 10)).map(|d| d.ordinal());
            if age.is_some_and(|age| age < 20)
                && !matches!((days(d), days(dated)), (Some(on), Some(then)) if on - then <= 92)
            {
                continue;
            }
            let Some(v) = self.noted(person::bmi(w.kg, "kg", cm)) else {
                continue;
            };
            let found = age
                .filter(|&age| age < 20)
                .and_then(|_| self.percentile(Key::Bmi, d, v));
            let p = found.map_or_else(String::new, |(_, p)| p);
            let from = format!(
                "weight {} ({}), height {}",
                weight(w.kg),
                w.from,
                person::text(cm, tall)
            );
            rows.push(vec![
                d.to_owned(),
                "BMI".to_owned(),
                format!("{} kg/m²", n(v, 1)),
                p,
                from,
            ]);
        }
        for &(date, cm) in &heights {
            if !keep(date) {
                continue;
            }
            if let Some((a, p)) = self.percentile(Key::Height, date, cm) {
                child = true;
                let measure = if chart(a) == Chart::Who {
                    "Length"
                } else {
                    "Height"
                };
                rows.push(vec![
                    date.to_owned(),
                    measure.to_owned(),
                    person::text(cm, tall),
                    p,
                    format!("About this person; {} chart", chart(a).said()),
                ]);
            }
        }
        rows.sort_by(|a, b| b.get(..2).cmp(&a.get(..2)));
        let of_bmi: Vec<&Vec<String>> = rows
            .iter()
            .filter(|r| r.get(1).is_some_and(|m| m == "BMI"))
            .collect();
        let latest = of_bmi.first().and_then(|r| r.get(2));
        let counted = latest.map_or_else(String::new, |latest| {
            format!(
                "{} from the weights and heights · latest {latest}",
                counted(of_bmi.len(), "BMI")
            )
        });
        let lead = vec![counted, self.left_out(keep)];
        let note = if child {
            "BMI: each weight with the height in effect on its day (About this person); the number only. Percentiles: where a child's measurement falls, for age and sex, on the WHO Child Growth Standards (to 2 years) or the CDC growth charts (2 to 20); not what that means."
        } else {
            "BMI: each weight with the height in effect on its day (About this person); the number only, with no category."
        };
        let cols = [
            ("Date", "day", Some(70)),
            ("Measure", "text", Some(50)),
            ("Value", "text", Some(70)),
            ("Percentile", "text", Some(70)),
            ("From", "text", None),
        ];
        block(&cols, rows)
            .with(lead, note, "No weights with a height in this period.", most)
            .of("measurements")
    }

    /// "4 of 62 readings above it", "None of 62 outside it", "No readings"; and whether that says there is none
    fn outside(sides: &[Side], what: &str) -> (String, bool) {
        if sides.is_empty() {
            return (format!("No {what}"), true);
        }
        let count = |side| sides.iter().filter(|&&s| s == side).count();
        let (high, low, all) = (count(Side::High), count(Side::Low), sides.len());
        if high == 0 && low == 0 {
            return (format!("None of {} outside it", thousands(all)), true);
        }
        // "1 of 1 reading above it"
        let word = if all != 1 {
            what
        } else {
            what.strip_suffix('s').unwrap_or(what)
        };
        if high != 0 && low != 0 {
            let both = format!(
                "{} of {} {word} above, {} below",
                thousands(high),
                thousands(all),
                thousands(low)
            );
            return (both, false);
        }
        let (some, way) = if high != 0 {
            (high, "above")
        } else {
            (low, "below")
        };
        let some = format!("{} of {} {word} {way} it", thousands(some), thousands(all));
        (some, false)
    }

    fn targets(&self, keep: Keep<'_>, most: Option<usize>) -> Block {
        self.check_targets();
        let own = targets::of(self.settings);
        let mmol = self.unit("lab", "si");
        let fahrenheit = self.unit("temperature", "F");
        let kg = self.unit("weight", "kg");
        let mut rows = Vec::new();
        let mut none = Vec::new();
        let mut lead = Vec::new();
        for measure in targets::MEASURES {
            let k = measure.id;
            let Some(Value::Object(t)) = own.get(k).filter(|t| truthy(t)) else {
                continue;
            };
            let name = match k {
                "bp" => "Blood pressure",
                "glucose" => "Glucose (meter)",
                "cgm" => "CGM time in range",
                "temp" => "Temperature",
                "spo2" => "Blood oxygen",
                "weight" => "Weight",
                _ => "Steps a day",
            };
            let bound = |key: &str| t.get(key).and_then(number);
            let said = |text: String, when: String| {
                vec![
                    name.to_owned(),
                    text,
                    text_of(t.get("by")),
                    text_of(t.get("on")),
                    when,
                ]
            };
            if k == "bp" {
                let sides: Vec<Side> = self
                    .pressures(keep)
                    .into_iter()
                    .map(|(_, sys, dia, _, _)| {
                        let of = |v: Number, low, high| {
                            targets::side(Some(v.real()), bound(low), bound(high), 0)
                        };
                        match of(sys, "sysLow", "sysHigh") {
                            Side::Within => of(dia, "diaLow", "diaHigh"),
                            side => side,
                        }
                    })
                    .collect();
                let (when, says_none) = Self::outside(&sides, "readings");
                if says_none {
                    none.push(rows.len());
                }
                rows.push(said(targets::bp_text(t), when));
                continue;
            }
            // the unit written, the unit converted to and the places
            let (unit, to, places) = match k {
                "glucose" | "cgm" if mmol => ("mmol/L", Some("mmol/L"), 1),
                "glucose" | "cgm" => ("mg/dL", Some("mg/dL"), 0),
                "temp" if fahrenheit => ("°F", Some("F"), 1),
                "temp" => ("°C", Some("C"), 1),
                "weight" if kg => ("kg", Some("kg"), 1),
                "weight" => ("lb", Some("lb"), 1),
                "spo2" => ("%", None, 0),
                _ => ("steps", None, 0),
            };
            let convert = |v: Option<f64>| match to {
                Some(to) => targets::from_canonical(k, v, to),
                None => v,
            };
            let (low, high) = (convert(bound("low")), convert(bound("high")));
            let text = targets::range_text(
                low,
                high,
                |v| {
                    if k == "steps" {
                        grouped(&format_fixed(v, 0))
                    } else {
                        n(v, places)
                    }
                },
                unit,
            );
            let sides = |values: Vec<Option<f64>>| -> Vec<Side> {
                let places = i32::from(places);
                let values = values.into_iter().flatten();
                values
                    .map(|v| targets::side(Some(v), low, high, places))
                    .collect()
            };
            let (when, says_none) = match k {
                "glucose" => {
                    let readings = self.meter(keep, mmol);
                    let values = readings
                        .iter()
                        .map(|(_, r)| convert(num(r.get(1).copied())));
                    Self::outside(&sides(values.collect()), "readings")
                }
                "cgm" => self.own_range(keep, t, &text, unit, mmol, &mut lead),
                "temp" => {
                    let values = self
                        .temperatures(keep)
                        .into_iter()
                        .map(|r| convert(Some(r.1.real())));
                    Self::outside(&sides(values.collect()), "readings")
                }
                "steps" => {
                    let days = self.points("steps").into_iter().filter(|(d, _)| keep(d));
                    let values = days.map(|(_, v)| Some(v.real()));
                    Self::outside(&sides(values.collect()), "days")
                }
                "spo2" => {
                    let days = self.points("spo2_avg").into_iter().filter(|(d, _)| keep(d));
                    let mut values: Vec<Option<f64>> = days.map(|(_, v)| Some(v.real())).collect();
                    let ones = self.single_oxygen(keep).into_iter();
                    values.extend(ones.map(|r| Some(r.1.real())));
                    Self::outside(&sides(values), "readings")
                }
                _ => {
                    // the scale's and typed days, in the unit shown, less the scale's left out, which is said
                    let to_kg = self.to_kg();
                    let kept = self.scale().kept.iter().filter(|(d, _)| keep(d));
                    let values = kept.map(|&(_, v)| convert(Some(v.real() * to_kg)));
                    let (mut when, says_none) = Self::outside(&sides(values.collect()), "weights");
                    let gone = self.scale().gone.iter().filter(|d| keep(d)).count();
                    if gone != 0 {
                        when = format!("{when}; {} left out", thousands(gone));
                    }
                    lead.push(self.left_out(keep));
                    (when, says_none)
                }
            };
            if says_none {
                none.push(rows.len());
            }
            rows.push(said(text, when));
        }
        if !rows.is_empty() {
            let steps = if own.get("steps").is_some_and(truthy) {
                ", and each day's steps counted by the phone,"
            } else {
                ""
            };
            lead.insert(0, format!(
                "Each target as the person's care team gave it, typed in by them or their family: Sanguity doesn't suggest targets. The readings taken at home in this period{steps} are compared with each, as they're shown here."
            ));
        }
        let cols = [
            ("Measure", "text", Some(92)),
            ("Your target", "text", Some(100)),
            ("Set by", "text", Some(104)),
            ("Set on", "day", Some(54)),
            ("In this period", "text", None),
        ];
        let mut out = block(&cols, rows)
            .with(
                lead,
                "A blood pressure reading is above its target when its systolic or diastolic is; blood oxygen is each day's average from the watch and each reading typed in; weight, the smart scale's and those typed in; steps, each day's count from the phone. Readings taken at visits aren't compared. Standard published ranges stay labelled as their publisher's. Not medical advice.",
                "No targets entered.",
                most,
            )
            .of("targets");
        out.none = none;
        out
    }

    /// The share of the period's CGM readings in the person's own range, said in a line beside the standard one
    fn own_range(
        &self,
        keep: Keep<'_>,
        target: &Map,
        text: &str,
        unit: &str,
        mmol: bool,
        lead: &mut Vec<String>,
    ) -> (String, bool) {
        let (low, high) = targets::cgm_bounds(target);
        let points = self
            .metric("glucose_dist")
            .map_or(&[][..], |m| list(m, "pts"));
        let read = |p: &'a Value| {
            let [day, dist] = row(p) else {
                return None;
            };
            let counted = row(dist).iter().all(|n| number(n).is_some());
            counted.then_some((day_of(day)?, dist))
        };
        let got: Vec<targets::Counts> = points
            .iter()
            .filter_map(|p| {
                let (day, dist) = self.noted(read(p))?;
                if !keep(day) {
                    return None;
                }
                self.noted(targets::own_counts(dist, low, high))
            })
            .collect();
        let average = self.points("glucose_avg");
        let cgm: Vec<&str> = average.iter().map(|p| p.0).filter(|d| keep(d)).collect();
        if got.is_empty() {
            return if cgm.is_empty() {
                ("No CGM days".to_owned(), true)
            } else {
                ("Not known for these days".to_owned(), false)
            };
        }
        let total = money::sum(got.iter().map(|x| x.total));
        let share = |part: fn(&targets::Counts) -> f64| {
            percent(Some(100.0 * money::sum(got.iter().map(part)) / total))
        };
        let (inside, count) = (self.by_day("glucose_in"), self.by_day("glucose_n"));
        let readings = |d: &str| count.get(d).map_or(0, |v| v.real().trunc() as i64);
        let all = cgm.iter().map(|d| readings(d)).fold(0, i64::saturating_add);
        let standard = (all != 0).then(|| {
            let each = cgm
                .iter()
                .map(|d| weighed(inside.get(d).copied(), readings(d)));
            money::sum_numbers(each) / all as f64
        });
        let (s1, s2) = if mmol { ("3.9", "10.0") } else { ("70", "180") };
        let days = counted(got.len(), "CGM day");
        let (within, below, above) = (share(|x| x.inside), share(|x| x.below), share(|x| x.above));
        let mut said = format!(
            "CGM time in your own range ({text}, your target): {within} of readings over {days}, {below} below it and {above} above it"
        );
        if let Some(standard) = standard {
            said = format!(
                "{said}; in the standard published range ({s1}–{s2} {unit}): {}",
                percent(Some(standard))
            );
        }
        said.push('.');
        if cgm.len() > got.len() {
            said = format!(
                "{said} {} of the CGM days came before Sanguity kept what this needs.",
                cgm.len() - got.len()
            );
        }
        lead.push(said);
        (format!("{within} in it, {days}"), false)
    }

    /// The sections this profile has something for, in order
    pub fn offered(&self) -> Vec<&'static str> {
        self.check_targets();
        self.check_person();
        let has = |key: &str| self.watch.get(key).is_some_and(truthy);
        let some = |key: &str| !self.points(key).is_empty();
        let listed = |id: &str| match id {
            "home_bp" => has("bp_readings"),
            "glucose" => {
                has("glucose_readings")
                    || self
                        .metrics
                        .iter()
                        .any(|(k, m)| k.starts_with("glucose_") && m.get("pts").is_some_and(truthy))
            }
            "temperature" => has("temp_readings"),
            "oxygen" => some("spo2_avg") || has("spo2_readings"),
            "respiratory" => some("resp"),
            "vo2max" => some("vo2max"),
            "immunizations" => self.vaccines().next().is_some(),
            "ecg" => has("ecg"),
            "bmi" => {
                let person = &self.person;
                !person.heights.is_empty()
                    && (!person.birth_date.is_empty() && !person.sex.is_empty()
                        || !self.weights().is_empty())
            }
            "targets" => !targets::of(self.settings).is_empty(),
            "medlog" => self.medlog.is_some_and(|m| !m.doses.is_empty()),
            _ => false,
        };
        SECTIONS
            .iter()
            .map(|s| s.id)
            .filter(|id| listed(id))
            .collect()
    }

    /// The sections wanted that are made here, in their order, each with the days `keep` takes; one that lists
    /// everything by `history` when given. At most `most` rows of each.
    pub fn blocks(
        &self,
        wanted: &[&str],
        keep: &dyn Fn(&str) -> bool,
        history: Option<&dyn Fn(&str) -> bool>,
        most: Option<usize>,
    ) -> Result<Vec<(&'static str, Block)>, LogicError> {
        let mut out = Vec::new();
        for s in SECTIONS.iter().filter(|s| wanted.contains(&s.id)) {
            let keep = match history {
                Some(history) if HISTORY.contains(&s.id) => history,
                _ => keep,
            };
            let block = match s.id {
                "home_bp" => self.home_bp(keep, most),
                "glucose" => self.glucose(keep, most),
                "temperature" => self.temperature(keep, most),
                "oxygen" => self.oxygen(keep, most),
                "respiratory" => self.daily(
                    "resp",
                    "Rate",
                    "The watch's or phone's daily respiratory rate, as it measured it.",
                    keep,
                    most,
                ),
                "vo2max" => self.daily(
                    "vo2max",
                    "VO2 max",
                    "Estimated by the watch from heart rate and movement, as it gave them.",
                    keep,
                    most,
                ),
                "immunizations" => self.immunizations(keep, most),
                "ecg" => self.ecg(keep, most),
                "bmi" => self.bmi(keep, most),
                "targets" => self.targets(keep, most),
                "medlog" => match self.medlog {
                    Some(medlog) => self.medication_log(medlog, keep, most)?,
                    None => continue,
                },
                _ => continue,
            };
            out.push((s.id, block));
        }
        Ok(out)
    }
}
