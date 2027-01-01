//! Units, conversions and unit labels, as `server/units.py` has them: which values can be shown in another unit and by
//! exactly what factor, and which series of a test's can't and are named for their unit.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::OnceLock;

use pycompat::decimal::Dec;
use pycompat::json::{Int, Object, Value, py_str};
use pycompat::number::format_fixed;
use pycompat::re::{Flags, Match, Regex};
use pycompat::text::{casefold, decimal, is_space, is_word, lower, nfkc, strip};
use vault::password::Pepper;

use crate::keys::marks::unit_choice;
use crate::keys::names::{unit_for, unit_key};
use crate::labs::names::LabNames;
use crate::snapshot::records::{Map, Records, Series};
use crate::snapshot::rows::UnitChoiceRow;

/// On a series named for its unit: its test, the chart's unit, its code and what was chosen
pub const ASKED: &str = "unitAsk";
/// On a series said to be its chart's unit written another way: that unit
pub const ALIAS: &str = "unitAlias";
/// Tests offered as "another test", at most
pub const TARGETS_MOST: usize = 100;

/// A test's conventional unit, SI unit and molar mass in g/mol, none for a change of prefix alone
const TESTS: [(&str, &str, &str, Option<&str>); 9] = [
    ("Glucose, Blood", "mg/dL", "mmol/L", Some("180.156")),
    ("Creatinine", "mg/dL", "umol/L", Some("113.12")),
    ("BUN", "mg/dL", "mmol/L", Some("28.014")),
    ("Calcium", "mg/dL", "mmol/L", Some("40.078")),
    ("Magnesium", "mg/dL", "mmol/L", Some("24.305")),
    ("Hemoglobin", "g/dL", "g/L", None),
    ("MCHC", "g/dL", "g/L", None),
    ("Albumin", "g/dL", "g/L", None),
    ("Total Protein", "g/dL", "g/L", None),
];

// by definition
const LB_KG: &str = "0.45359237";
const IN_CM: &str = "2.54";

// exact prefixes: mass, amount of substance and volume; a unit "<amount>/<volume>" scales by their ratio
const MASS: [(&str, i32); 6] = [
    ("g", 0),
    ("mg", -3),
    ("ug", -6),
    ("mcg", -6),
    ("ng", -9),
    ("pg", -12),
];
/// "meq" is kept apart from "mmol"
const MOL: [(&str, i32); 7] = [
    ("mol", 0),
    ("mmol", -3),
    ("umol", -6),
    ("nmol", -9),
    ("pmol", -12),
    ("meq", -3),
    ("eq", 0),
];
const VOL: [(&str, i32); 5] = [("l", 0), ("dl", -1), ("ml", -3), ("ul", -6), ("fl", -15)];
const COUNTS: [(&str, &str); 8] = [
    ("10*9/l", "k/ul"),
    ("x10e9/l", "k/ul"),
    ("10^9/l", "k/ul"),
    ("giga/l", "k/ul"),
    ("10*12/l", "m/ul"),
    ("x10e12/l", "m/ul"),
    ("10^12/l", "m/ul"),
    ("tera/l", "m/ul"),
];
/// Counts of cells per volume, only to tell which are one unit: they're never converted or joined by themselves
const CELLS: [(&str, i64); 19] = [
    ("", 0),
    ("#", 0),
    ("k", 3),
    ("thou", 3),
    ("thousand", 3),
    ("thousands", 3),
    ("tsd", 3),
    ("m", 6),
    ("mil", 6),
    ("mill", 6),
    ("million", 6),
    ("millions", 6),
    ("mio", 6),
    ("bil", 9),
    ("billion", 9),
    ("giga", 9),
    ("t", 12),
    ("trillion", 12),
    ("tera", 12),
];
/// The volumes a count of cells is per, besides those of `VOL`
const CELLS_VOL: [(&str, i64); 8] = [
    ("mcl", -6),
    ("microliter", -6),
    ("microlitre", -6),
    ("mm3", -6),
    ("cmm", -6),
    ("cumm", -6),
    ("nl", -9),
    ("pl", -12),
];
const PREFIX: [(&str, i64); 9] = [
    ("", 0),
    ("k", 3),
    ("d", -1),
    ("c", -2),
    ("m", -3),
    ("u", -6),
    ("n", -9),
    ("p", -12),
    ("f", -15),
];
const WEIGHT: [(&str, &str); 4] = [("lb", "lb"), ("lbs", "lb"), ("[lb_av]", "lb"), ("kg", "kg")];
const TEMP: [(&str, &str); 8] = [
    ("°f", "F"),
    ("f", "F"),
    ("degf", "F"),
    ("[degf]", "F"),
    ("°c", "C"),
    ("c", "C"),
    ("cel", "C"),
    ("degc", "C"),
];
const LENGTH: [(&str, &str); 5] = [
    ("cm", "cm"),
    ("in", "in"),
    ("[in_i]", "in"),
    ("inch", "in"),
    ("inches", "in"),
];

fn find<T: Copy>(table: &[(&str, T)], key: &str) -> Option<T> {
    let found = table.iter().find(|(k, _)| *k == key);
    found.map(|&(_, v)| v)
}

/// Whether Python takes the value for true
pub(crate) fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Int(n)) => *n != Int::Small(0),
        Some(Value::Float(x) | Value::Decimal(x, _)) => *x != 0.0,
        Some(Value::Str(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// `str(value or "")`
pub(crate) fn text_of(value: Option<&Value>) -> String {
    match value {
        Some(v) if truthy(value) => py_str(v),
        _ => String::new(),
    }
}

/// What a unit's value is counted in, for looking values up by
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Base {
    /// A dimension a prefix changes: "mass", "mol" or "mol:eq"
    Scale(&'static str),
    /// A unit of its own
    Unit(String),
}

/// One choice of the "units" setting a value can be shown in: value x `a` + `b`
#[derive(Clone)]
pub struct Conversion {
    pub choice: &'static str,
    pub unit: String,
    pub a: f64,
    pub b: Value,
}

#[derive(Clone, Default)]
pub struct Conversions(pub Vec<Conversion>);

/// The significant figures a number is written with
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Figures(pub usize);

/// A series that may be asked about: its code, and the factor from its unit to the chart's
#[derive(Clone)]
pub struct Pair {
    pub code: Option<String>,
    pub factor: Option<Dec>,
}

/// What a person said of results in a unit that can't be converted
#[derive(Clone)]
pub struct Choice {
    /// Its row's id, where it was read from one
    pub id: Option<i64>,
    pub choice: String,
    pub to_unit: String,
}

/// What a choice says of results beside a chart
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Chosen {
    Alias,
    Apart,
}

/// A profile's unit choices, found by test, code and unit
pub struct UnitChoices<'a> {
    pepper: &'a Pepper,
    held: BTreeMap<String, Choice>,
}

impl<'a> UnitChoices<'a> {
    pub fn new(pepper: &'a Pepper) -> UnitChoices<'a> {
        UnitChoices {
            pepper,
            held: BTreeMap::new(),
        }
    }

    /// One kept choice, by its lookup and its opened value
    pub fn add(&mut self, lookup: &str, value: &Value) {
        self.keep(lookup, None, value);
    }

    fn keep(&mut self, lookup: &str, id: Option<i64>, value: &Value) {
        let field = |key| match value {
            Value::Object(map) => match map.get(key) {
                Some(Value::Str(text)) => text.clone(),
                _ => String::new(),
            },
            _ => String::new(),
        };
        let choice = Choice {
            id,
            choice: field("choice"),
            to_unit: field("to_unit"),
        };
        self.held.insert(lookup.to_owned(), choice);
    }

    pub fn of(rows: &[UnitChoiceRow], pepper: &'a Pepper) -> UnitChoices<'a> {
        let mut out = UnitChoices::new(pepper);
        for row in rows {
            out.keep(&row.lookup, Some(row.id), &row.value);
        }
        out
    }

    pub fn get(&self, test: &str, code: Option<&str>, unit: &str) -> Option<&Choice> {
        if self.held.is_empty() {
            return None;
        }
        self.held.get(&unit_choice(self.pepper, test, code, unit))
    }
}

impl Conversions {
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// `{choice: [unit, a, b]}`
    pub fn to_value(&self) -> Value {
        let entry = |c: &Conversion| {
            let held = vec![Value::Str(c.unit.clone()), Value::Float(c.a), c.b.clone()];
            (c.choice.to_owned(), Value::Array(held))
        };
        Value::Object(self.0.iter().map(entry).collect())
    }
}

/// A unit as this table reads it for a test
fn read_unit(canon: &str, u: &str) -> String {
    let u = unit_for(canon, u);
    match find(&COUNTS, &u) {
        Some(counted) => counted.to_owned(),
        None => u,
    }
}

/// (dimension, power of ten) for a "<prefix>/<volume>" unit
fn scale(u: &str) -> Option<(&'static str, i32)> {
    let (top, bottom) = u.split_once('/').unwrap_or((u, ""));
    let volume = find(&VOL, bottom)?;
    if let Some(power) = find(&MASS, top) {
        return Some(("mass", power - volume));
    }
    let power = find(&MOL, top)?;
    let dimension = if top.ends_with("eq") { "mol:eq" } else { "mol" };
    Some((dimension, power - volume))
}

/// A unit lowercase without its ends' white space and its spaces
fn key(u: &str) -> String {
    lower(strip(u)).replace(' ', "")
}

/// Whether this table can place unit u: a prefix per volume, or a weight, temperature or length
fn placed(canon: &str, u: &str) -> bool {
    let k = key(u);
    scale(&read_unit(canon, u)).is_some()
        || find(&WEIGHT, &k).is_some()
        || find(&TEMP, &k).is_some()
        || find(&LENGTH, &k).is_some()
}

/// Both weights, both temperatures or both lengths: `conversions` puts those in the person's unit
fn kin(a: &str, b: &str) -> bool {
    let (a, b) = (key(a), key(b));
    [&WEIGHT[..], &TEMP[..], &LENGTH[..]]
        .iter()
        .any(|table| find(table, &a).is_some() && find(table, &b).is_some())
}

/// The ways one side of a unit reads: a power of ten and a base
fn readings(x: &str, volumes: bool) -> Vec<(i64, String)> {
    if x.is_empty() {
        return vec![(0, String::new())];
    }
    if volumes && let Some(power) = find(&VOL, x) {
        return vec![(i64::from(power), "\0l".to_owned())];
    }
    let base = |&(prefix, power): &(&str, i64)| {
        let rest = x.strip_prefix(prefix).filter(|rest| !rest.is_empty())?;
        Some((power, rest.to_owned()))
    };
    PREFIX.iter().filter_map(base).collect()
}

type Readings = (Vec<(i64, String)>, Vec<(i64, String)>);

fn parts(u: &str) -> Option<Readings> {
    let u = lower(strip(u))
        .replace(' ', "")
        .replace(['µ', 'μ'], "u")
        .replace("mcg", "ug");
    let (top, bottom) = u.split_once('/').unwrap_or((&u, ""));
    (!top.is_empty()).then(|| (readings(top, false), readings(bottom, true)))
}

/// One base unit a power of ten other than 1 apart: "IU/mL" and "IU/L", "kg" and "g", "mg/24h" and "g/24h"
fn apart_by_ten(a: &str, b: &str) -> bool {
    let (Some((top_a, bottom_a)), Some((top_b, bottom_b))) = (parts(a), parts(b)) else {
        return false;
    };
    top_a.iter().any(|ta| {
        top_b.iter().any(|tb| {
            ta.1 == tb.1
                && bottom_a.iter().any(|ba| {
                    bottom_b
                        .iter()
                        .any(|bb| ba.1 == bb.1 && ta.0 - ba.0 != tb.0 - bb.0)
                })
        })
    })
}

/// A fixed pattern; none only where it can't be read, which the tests' answers would show
fn pattern(
    cell: &'static OnceLock<Option<Regex>>,
    source: &str,
    flags: Flags,
) -> Option<&'static Regex> {
    cell.get_or_init(|| Regex::new(source, flags).ok()).as_ref()
}

/// What a unit's words say that makes another quantity of it: a logarithm, or a D-dimer in FEU or in DDU
fn says(u: &str) -> BTreeSet<usize> {
    static SAYS: OnceLock<Option<Regex>> = OnceLock::new();
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    let source = r"\b(?:(log)(?:10)?|(feu|fibrinogen equiv\w*)|(ddu|d-dimer units?))\b";
    let head = pycompat::text::first(u, 200);
    let found = pattern(&SAYS, source, flags).map(|regex| regex.find_all(head));
    let Some(Ok(found)) = found else {
        return BTreeSet::new();
    };
    let which = |m: &Match| (1..=3).find(|&i| m.group(i).is_some());
    found.iter().filter_map(which).collect()
}

/// What a unit says as a count of cells per volume
#[derive(Clone, Copy, PartialEq, Eq)]
enum Count {
    /// Its power of ten per litre
    Sized(i64),
    /// It reads as a count, of a size not known
    Unsized,
}

const SUPERSCRIPTS: &str = "⁰¹²³⁴⁵⁶⁷⁸⁹";

/// `(?:th|ts|mil(?!li(?!on))|mio)[a-z]*`, a number or signs alone: an amount that reads as a count
fn countish(top: &str) -> bool {
    let all = |rest: &str| rest.bytes().all(|b| b.is_ascii_lowercase());
    let mut chars = top.chars();
    let numbers = chars.next().is_some_and(|c| decimal(c).is_some())
        && chars.all(|c| decimal(c).is_some() || "*^e.,()+-".contains(c));
    let signs = !top.is_empty() && !top.chars().any(is_word);
    let mil = top
        .strip_prefix("mil")
        .is_some_and(|rest| (!rest.starts_with("li") || rest.starts_with("lion")) && all(rest));
    let words = ["th", "ts", "mio"]
        .iter()
        .any(|start| top.strip_prefix(start).is_some_and(all));
    numbers || signs || mil || words
}

/// The size a power of ten is written with: "10*3", "10(3)", "10e+3", "1000"
fn power_of_ten(top: &str) -> Option<i64> {
    let rest = top.strip_prefix("10")?;
    let after = rest.trim_start_matches(['*', '^', 'e', '(', '+']);
    if after.len() < rest.len() {
        let digits = after.strip_suffix(')').unwrap_or(after);
        let mut size = 0;
        let mut count = 0;
        for c in digits.chars() {
            size = size * 10 + i64::from(decimal(c)?);
            count += 1;
            if count > 2 {
                return None;
            }
        }
        return (count > 0).then_some(size);
    }
    if !rest.bytes().all(|b| b == b'0') {
        return None;
    }
    i64::try_from(rest.len()).ok().map(|zeros| 1 + zeros)
}

/// `top` without "cell", "cells" and the brackets around them
fn without_cells(top: &str) -> String {
    let mut out = String::new();
    let mut rest = top;
    loop {
        let inside = rest.strip_prefix('(').unwrap_or(rest);
        if let Some(after) = inside.strip_prefix("cell") {
            let after = after.strip_prefix('s').unwrap_or(after);
            rest = after.strip_prefix(')').unwrap_or(after);
            continue;
        }
        let mut chars = rest.chars();
        let Some(c) = chars.next() else { return out };
        out.push(c);
        rest = chars.as_str();
    }
}

/// Superscript digits as "^" and plain ones, without a leading "x"
fn raised(top: &str) -> String {
    let mut out = String::new();
    let mut run = String::new();
    for c in top.chars().map(Some).chain([None]) {
        match c {
            Some(c) if SUPERSCRIPTS.contains(c) => run.push(c),
            _ => {
                if !run.is_empty() {
                    out.push('^');
                    out.push_str(&nfkc(&run));
                    run.clear();
                }
                out.extend(c);
            }
        }
    }
    match out.strip_prefix(['x', '×']) {
        Some(rest) if rest.chars().next().is_some_and(|c| c != '\n') => rest.to_owned(),
        _ => out,
    }
}

/// What unit u says as a count of cells per volume; none for anything else ("copies/mL", "%", "g/L")
fn count_of(canon: &str, u: &str) -> Option<Count> {
    let head = pycompat::text::first(u, 100);
    if head.replace(' ', "") == "G/L" {
        return Some(Count::Sized(9)); // giga per litre: "g/L" is grams
    }
    let read = read_unit(canon, head).replacen("per", "/", 1);
    let (top, bottom) = read.split_once('/')?;
    let volume = find(&CELLS_VOL, bottom).or_else(|| find(&VOL, bottom).map(i64::from))?;
    let top = raised(&without_cells(top));
    let size = if top == "t" && bottom != "l" {
        None
    } else {
        match power_of_ten(&top) {
            Some(size) => Some(size),
            None => find(&CELLS, &top),
        }
    };
    match size {
        Some(size) => Some(Count::Sized(size - volume)),
        None => countish(&top).then_some(Count::Unsized),
    }
}

/// The tests a unit is read by a rule of its own for
pub fn unit_rule(canon: &str) -> Option<&'static str> {
    match canon {
        "Sodium, Blood" | "Potassium, Blood" | "Chloride, Blood" | "Anion Gap" | "CO2" => {
            Some("CO2")
        }
        "MCHC" => Some("MCHC"),
        _ => None,
    }
}

/// The exact factor that turns a value in unit a into one in b by a change of prefix
pub fn exact_factor(canon: &str, a: &str, b: &str) -> Option<Dec> {
    let (a, b) = (read_unit(canon, a), read_unit(canon, b));
    if a == b {
        return Dec::parse("1");
    }
    let (from, to) = (scale(&a)?, scale(&b)?);
    if from.0 != to.0 {
        return None;
    }
    Dec::pow10(from.1 - to.1)
}

/// A unit's base, and the factor into it by a test's [`unit_rule`]: two units convert where their bases are one
pub fn exact_form(rule: Option<&str>, u: &str) -> Option<(Base, Dec)> {
    let u = read_unit(rule.unwrap_or_default(), u);
    match scale(&u) {
        Some((dimension, power)) => Some((Base::Scale(dimension), Dec::pow10(power)?)),
        None => Some((Base::Unit(u), Dec::parse("1")?)),
    }
}

/// [`exact_factor`], or for a test with a molar mass, mass per volume to amount per volume and back
pub fn lab_factor(canon: &str, a: &str, b: &str) -> Option<Dec> {
    if let Some(factor) = exact_factor(canon, a, b) {
        return Some(factor);
    }
    let mass = TESTS.iter().find(|t| t.0 == canon)?.3?;
    let from = scale(&read_unit(canon, a))?;
    let to = scale(&read_unit(canon, b))?;
    if !matches!((from.0, to.0), ("mass", "mol") | ("mol", "mass")) {
        return None;
    }
    let mass = Dec::parse(mass)?;
    let factor = Dec::pow10(from.1 - to.1)?;
    if from.0 == "mass" {
        factor.div(&mass)
    } else {
        factor.mul(&mass)
    }
}

/// Whether a person may say a and b are one unit written two ways. `said`: they have said so already, which holds
/// unless both sizes of a count are known and differ.
pub fn may_alias(canon: &str, a: &str, b: &str, said: bool) -> bool {
    let (count_a, count_b) = (count_of(canon, a), count_of(canon, b));
    if let (Some(Count::Sized(x)), Some(Count::Sized(y))) = (count_a, count_b) {
        return x == y;
    }
    if !said && (count_a.is_some() || count_b.is_some()) {
        return false;
    }
    if (placed(canon, a) && placed(canon, b)) || apart_by_ten(a, b) || says(a) != says(b) {
        return false;
    }
    let (a, b) = (strip(a), strip(b));
    !((a == "%" && b.contains('/')) || (b == "%" && a.contains('/')))
}

/// The choices a value in this unit can be shown in, for a test by its name on the charts ("" for none). `change`: the
/// values are differences, so nothing with an offset applies.
pub fn conversions(canon: &str, unit: &str, change: bool) -> Conversions {
    let k = key(unit);
    let none = Value::Int(Int::Small(0));
    let by = |factor: &str, forward: bool| {
        let factor = Dec::parse(factor)?;
        let factor = if forward {
            factor
        } else {
            Dec::parse("1")?.div(&factor)?
        };
        Some(factor.to_f64())
    };
    let conversion = |choice, unit: &str, a, b| Conversion {
        choice,
        unit: unit.to_owned(),
        a,
        b,
    };
    let mut out = Vec::new();
    if let Some(have) = find(&WEIGHT, &k) {
        for choice in ["lb", "kg"] {
            if choice != have
                && let Some(a) = by(LB_KG, have == "lb")
            {
                out.push(conversion(choice, choice, a, none.clone()));
            }
        }
    } else if let Some(have) = find(&LENGTH, &k) {
        for (choice, shown) in [("cm", "cm"), ("ftin", "in")] {
            if shown != have
                && let Some(a) = by(IN_CM, have == "in")
            {
                out.push(conversion(choice, shown, a, none.clone()));
            }
        }
    } else if let Some(have) = find(&TEMP, &k) {
        // C = (F - 32) x 5/9 = F x 5/9 - 160/9; F = C x 9/5 + 32
        if !change {
            out.push(match have {
                "F" => conversion("C", "°C", 5.0 / 9.0, Value::Float(-160.0 / 9.0)),
                _ => conversion("F", "°F", 9.0 / 5.0, Value::Int(Int::Small(32))),
            });
        }
    } else if let Some(&(_, conventional, si, _)) = TESTS.iter().find(|t| t.0 == canon) {
        let have = read_unit(canon, unit);
        for (choice, target) in [("conventional", conventional), ("si", si)] {
            if have != read_unit(canon, target)
                && let Some(f) = lab_factor(canon, unit, target)
            {
                let shown = target.replace("umol", "µmol");
                out.push(conversion(choice, &shown, f.to_f64(), none.clone()));
            }
        }
    }
    Conversions(out)
}

/// The conversion this person chose (`prefs`: the "units" setting) of a series' "conv": its unit, a and b
pub fn choose(conv: &Value, prefs: &Value) -> Option<(String, f64, f64)> {
    let (Value::Object(conv), Value::Object(prefs)) = (conv, prefs) else {
        return None;
    };
    for (choice, held) in conv {
        let choice = choice.as_str();
        let part = match choice {
            "conventional" | "si" => "lab",
            "lb" | "kg" => "weight",
            "F" | "C" => "temperature",
            "cm" | "ftin" => "height",
            _ => continue,
        };
        let chosen = matches!(prefs.get(part), Some(Value::Str(c)) if c == choice);
        if let Value::Array(c) = held
            && chosen
            && let [unit, a, b] = c.as_slice()
        {
            return Some((py_str(unit), number(a)?, number(b)?));
        }
    }
    None
}

/// `float(value)` of a number
pub(crate) fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

/// The significant figures a number is written with ("0.50" 2, "120" 3, "<5" 1; 3 where it isn't one)
pub fn sig(text: &str) -> Figures {
    let head = text.split(['e', 'E']).next().unwrap_or_default();
    let from = head.trim_start_matches(|c| decimal(c).is_none());
    if from.is_empty() {
        return Figures(3);
    }
    let digits = from
        .chars()
        .take_while(|&c| decimal(c).is_some() || matches!(c, '.' | ',' | '\''))
        .filter(|&c| decimal(c).is_some())
        .skip_while(|&c| c == '0')
        .count();
    Figures(digits.max(1))
}

/// A converted number to as many significant figures as it was reported with, at least 3
pub fn fmt(x: f64, figures: Figures) -> String {
    if x == 0.0 {
        return "0".to_owned();
    }
    let figures = u32::try_from(figures.0.clamp(3, 1000)).unwrap_or(3);
    let places = f64::from(figures) - 1.0 - libm::floor(libm::log10(x.abs()));
    // 0 to 100, and whole
    let places = places.clamp(0.0, 100.0);
    let places = (0..100_u8).find(|&p| f64::from(p) >= places).unwrap_or(100);
    format_fixed(x, places)
}

/// The name of a series, "" included; none where it isn't a text
fn name_of(series: &Series) -> Option<&str> {
    if !series.name.is_empty() {
        return Some(&series.name);
    }
    match series.rest.get("name") {
        Some(Value::Str(name)) => Some(name),
        _ => None,
    }
}

fn set_name(series: &mut Series, name: String) {
    let held = if name.is_empty() {
        Value::Str(String::new())
    } else {
        Value::Null
    };
    series.rest.insert("name", held);
    series.name = name.into_boxed_str();
}

/// A series' test as the records chart it: the name it had before it was named for its unit, else its name
pub fn test_of(series: &Series) -> String {
    if let Some(Value::Object(asked)) = series.rest.get(ASKED)
        && let Some(Value::Str(test)) = asked.get("test")
    {
        return test.clone();
    }
    match name_of(series) {
        Some(name) => name.to_owned(),
        None => text_of(series.rest.get("name")),
    }
}

/// A series' LOINC code: its own, else its key's
pub fn loinc(series: &Series) -> Option<String> {
    let own = strip(&text_of(series.rest.get("loinc"))).to_owned();
    if !own.is_empty() {
        return Some(own);
    }
    let Some(Value::Str(key)) = series.rest.get("key") else {
        return None;
    };
    let code = strip(key.strip_prefix("loinc:")?.split('|').next()?);
    (!code.is_empty()).then(|| code.to_owned())
}

/// A series' test by the name `lab-aliases.json` has for it
pub fn canon(series: &Series, names: &LabNames) -> String {
    let name = strip(&test_of(series)).to_owned();
    let code = loinc(series).unwrap_or_default();
    match names.canonical(&name, &code) {
        Some(canon) => canon.to_owned(),
        None => name,
    }
}

/// A series' code for whether two join: its own, else the one the list gives its name
pub fn code(series: &Series, names: &LabNames) -> Option<String> {
    loinc(series).or_else(|| names.loinc_of(&canon(series, names)).map(str::to_owned))
}

fn unit_of(series: &Series) -> &str {
    series.unit.as_deref().unwrap_or_default()
}

/// Whether a series, beside its test's chart, may be asked about: both units' forms are something and differ, the two
/// have one code and aren't both weights, temperatures or lengths
pub fn pair(series: &Series, chart: &Series, names: &LabNames) -> Option<Pair> {
    let (unit, to) = (unit_of(series), unit_of(chart));
    let (a, b) = (unit_key(unit), unit_key(to));
    if a == b || a.is_empty() || b.is_empty() || kin(unit, to) {
        return None;
    }
    let mine = code(series, names);
    if mine != code(chart, names) {
        return None;
    }
    Some(Pair {
        factor: lab_factor(&canon(series, names), unit, to),
        code: mine,
    })
}

/// What a choice says of results in `unit` beside a chart in unit `to`: none where they're to be asked about again
pub fn holds(said: Option<&Choice>, canon: &str, unit: &str, to: &str) -> Option<Chosen> {
    let said = said?;
    if said.choice == "alias"
        && unit_key(&said.to_unit) == unit_key(to)
        && may_alias(canon, unit, to, true)
    {
        return Some(Chosen::Alias);
    }
    (said.choice == "apart").then_some(Chosen::Apart)
}

/// The tests results of `test` in `unit` may be said to be: the first series of each other name, whose unit has the
/// unit's form or is a power of ten from it; by name, at most `most`, each with its unit
pub fn unit_targets(
    labs: &[Series],
    test: &str,
    unit: &str,
    most: usize,
    skip: &[&str],
    names: &LabNames,
) -> Vec<(String, String)> {
    let mut seen = BTreeSet::new();
    let form = unit_key(unit);
    let mut out: Vec<(String, String)> = Vec::new();
    for series in labs {
        let vitals = matches!(series.rest.get("panel"), Some(Value::Str(p)) if p == "Vitals");
        if truthy(series.rest.get("watch")) || vitals || series.rest.contains_key(ASKED) {
            continue;
        }
        let (Some(name), Some(to)) = (name_of(series), series.unit.as_deref()) else {
            continue;
        };
        if series.points.is_empty() || !seen.insert(name) {
            continue;
        }
        if name != test
            && !skip.contains(&name)
            && (unit_key(to) == form || exact_factor(&canon(series, names), unit, to).is_some())
        {
            out.push((name.to_owned(), to.to_owned()));
        }
    }
    out.sort_by_cached_key(|(name, _)| casefold(name));
    out.truncate(most);
    out
}

/// The name of a series that is charted by its unit: no watch's, with a name and a unit
fn charted(series: &Series) -> Option<&str> {
    series.unit.as_ref()?;
    name_of(series).filter(|_| !truthy(series.rest.get("watch")))
}

/// Each name's first series with results, by its place
fn first_of_each(labs: &[Series]) -> BTreeMap<String, usize> {
    let mut first = BTreeMap::new();
    for (at, series) in labs.iter().enumerate() {
        if let Some(name) = charted(series)
            && !series.points.is_empty()
        {
            first.entry(name.to_owned()).or_insert(at);
        }
    }
    first
}

/// Name each series in a unit with no exact conversion to its name's first series' for its unit,
/// "<test> (<unit>)", unless the person said it is that unit written another way. Names given before are put back
/// first, so naming again gives the same.
pub fn name_apart(labs: &mut [Series], choices: &UnitChoices, names: &LabNames) {
    for series in labs.iter_mut() {
        if let Some(Value::Object(asked)) = series.rest.remove(ASKED)
            && let Some(Value::Str(test)) = asked.get("test")
        {
            set_name(series, test.clone());
        }
        series.rest.remove(ALIAS);
    }
    let first = first_of_each(labs);
    // (test, unit's form) -> the unit as its first series of it spells it
    let mut spelled: BTreeMap<(String, String), String> = BTreeMap::new();
    let mut said = Vec::new();
    for (at, series) in labs.iter().enumerate() {
        let Some(test) = charted(series) else {
            continue;
        };
        let Some(&chart) = first.get(test) else {
            continue;
        };
        let results = !series.points.is_empty() || truthy(series.rest.get("txt"));
        if chart == at || !results {
            continue;
        }
        let Some(chart) = labs.get(chart) else {
            continue;
        };
        let Some(asked) = pair(series, chart, names).filter(|p| p.factor.is_none()) else {
            continue;
        };
        let (unit, to) = (unit_of(series), unit_of(chart));
        let choice = choices.get(test, asked.code.as_deref(), unit);
        let chosen = holds(choice, &canon(series, names), unit, to);
        said.push((at, test.to_owned(), to.to_owned(), asked.code, chosen));
    }
    for (at, test, to, code, chosen) in said {
        let Some(series) = labs.get_mut(at) else {
            continue;
        };
        if chosen == Some(Chosen::Alias) {
            series.rest.insert(ALIAS, Value::Str(to));
            continue;
        }
        let chosen = chosen.map_or(Value::Null, |_| Value::Str("apart".to_owned()));
        let asked: Object = [
            ("test", Value::Str(test.clone())),
            ("to", Value::Str(to)),
            ("code", code.map_or(Value::Null, Value::Str)),
            ("chosen", chosen),
        ]
        .into_iter()
        .collect();
        series.rest.insert(ASKED, Value::Object(asked));
        let unit = unit_of(series);
        let spelled = spelled
            .entry((test.clone(), unit_key(unit)))
            .or_insert_with(|| strip(unit).to_owned());
        let name = format!("{test} ({spelled})");
        set_name(series, name);
    }
}

fn set_conv(series: &mut Series, conv: &Conversions) {
    if conv.is_empty() {
        series.rest.remove("conv");
    } else {
        series.rest.insert("conv", conv.to_value());
    }
}

/// The join of a series to its name's first series' unit, and the conversions it then has of that unit's
fn joined(series: &Series, to: &str, names: &LabNames) -> Option<(f64, Option<Conversions>)> {
    let unit = unit_of(series);
    let canon = canon(series, names);
    if let Some(factor) = lab_factor(&canon, unit, to) {
        return Some((factor.to_f64(), None));
    }
    let alias = series.rest.get(ALIAS).filter(|a| truthy(Some(a)))?;
    let Value::Str(alias) = alias else {
        return None;
    };
    let same = unit_key(alias) == unit_key(to) && may_alias(&canon, unit, to, true);
    // in the person's units as the chart's first is
    same.then(|| (1.0, Some(conversions(&canon, to, false))))
}

/// Give each series its unit's comparable form ("uk"), the units it can be shown in ("conv") and, where it is in
/// another unit than its name's first series and converts to it, that join; and the records the conversions of the
/// units the page assumes itself ("unitConv")
pub fn annotate(records: &mut Records, names: &LabNames) {
    for series in &mut records.labs {
        series
            .rest
            .insert("uk", Value::Str(unit_key(unit_of(series))));
        let conv = conversions(&canon(series, names), unit_of(series), false);
        set_conv(series, &conv);
        series.rest.remove("join");
    }
    let first: BTreeMap<String, (String, Option<String>)> = first_of_each(&records.labs)
        .into_iter()
        .filter_map(|(name, at)| {
            let series = records.labs.get(at)?;
            Some((name, (unit_of(series).to_owned(), code(series, names))))
        })
        .collect();
    for series in &mut records.labs {
        let Some((to, theirs)) = charted(series).and_then(|name| first.get(name)) else {
            continue;
        };
        // another test of one name (a urine creatinine beside a serum one) is not joined
        if unit_key(unit_of(series)) == unit_key(to) || *theirs != code(series, names) {
            continue;
        }
        let Some((factor, conv)) = joined(series, to, names) else {
            continue;
        };
        let join = vec![Value::Str(to.clone()), Value::Float(factor)];
        series.rest.insert("join", Value::Array(join));
        if let Some(conv) = conv {
            set_conv(series, &conv);
        }
    }
    let lb = conversions("", "lb", false).to_value();
    let units = [("lb".to_owned(), lb)].into_iter().collect();
    records.rest.insert("unitConv", Value::Object(units));
}

/// Give each watch metric that can be shown in another unit its "conv": weights, never a change, and blood glucose by
/// the lab choice
pub fn annotate_watch(summary: &mut Map) {
    const GLUCOSE: [&str; 4] = ["glucose_meter", "glucose_avg", "glucose_min", "glucose_max"];
    if let Some(Value::Array(metrics)) = summary.get_mut("metrics") {
        for metric in metrics {
            let Value::Object(metric) = metric else {
                continue;
            };
            let key = text_of(metric.get("key"));
            let canon = if GLUCOSE.contains(&key.as_str()) {
                "Glucose, Blood"
            } else {
                ""
            };
            let unit = match metric.get("unit") {
                Some(Value::Str(unit)) => unit,
                _ => "",
            };
            let conv = conversions(canon, unit, key == "skin_temp");
            if !conv.is_empty() {
                metric.insert("conv", conv.to_value());
            }
        }
    }
    // readings typed in at home, in mg/dL: shown in this person's lab unit too
    if truthy(summary.get("glucose_readings")) {
        let conv = conversions("Glucose, Blood", "mg/dL", false).to_value();
        summary.insert("glucose_conv", conv);
    }
}

fn unit_norm(u: &str) -> String {
    let u = lower(u).replace(['µ', 'μ'], "u");
    u.chars().filter(|&c| !is_space(c)).collect()
}

/// " (unit)" to follow a lab's name, or "" where it has no unit or its name ends with that unit in brackets already
pub fn unit_after(name: &str, unit: &str) -> String {
    let u = strip(unit);
    let n = name.trim_end_matches(is_space);
    let named = n
        .strip_suffix(')')
        .and_then(|inside| inside.rsplit_once('('))
        .is_some_and(|(_, last)| unit_norm(last) == unit_norm(u));
    if u.is_empty() || named {
        String::new()
    } else {
        format!(" ({unit})")
    }
}

/// `re.sub` with a function; a search given up leaves the text as it is
fn replace(
    cell: &'static OnceLock<Option<Regex>>,
    source: &str,
    flags: Flags,
    text: String,
    with: impl Fn(&Match) -> String,
) -> String {
    let Some(Ok(found)) = pattern(cell, source, flags).map(|regex| regex.find_all(&text)) else {
        return text;
    };
    let mut out = String::with_capacity(text.len());
    let mut done = 0;
    for m in found {
        let Some((from, to)) = m.span(0) else {
            continue;
        };
        out.push_str(text.get(done..from).unwrap_or_default());
        out.push_str(&with(&m));
        done = to;
    }
    out.push_str(text.get(done..).unwrap_or_default());
    out
}

fn superscript(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            '-' => '⁻',
            '0'..='9' => SUPERSCRIPTS
                .chars()
                .nth(usize::from(decimal(c).unwrap_or_default()))
                .unwrap_or(c),
            _ => c,
        })
        .collect()
}

/// A unit as people write it: the codes reports carry (UCUM) said as on a lab printout, "10*3/uL" as 10³/µL,
/// "mm[Hg]" mmHg, "Cel" °C. Only for what is written out, never for what is stored or compared.
pub fn said(u: &str) -> String {
    static DEGREE: OnceLock<Option<Regex>> = OnceLock::new();
    static BRACKETS: OnceLock<Option<Regex>> = OnceLock::new();
    static BRACES: OnceLock<Option<Regex>> = OnceLock::new();
    static POWER: OnceLock<Option<Regex>> = OnceLock::new();
    static MICRO: OnceLock<Option<Regex>> = OnceLock::new();
    static SQUARE: OnceLock<Option<Regex>> = OnceLock::new();
    if u.is_empty() {
        return String::new();
    }
    if strip(u).eq_ignore_ascii_case("cel") {
        return "°C".to_owned();
    }
    let ascii = Flags {
        ascii: true,
        ..Flags::default()
    };
    let any_case = Flags {
        ignore_case: true,
        ascii: true,
        ..Flags::default()
    };
    let group = |m: &Match, i| m.group(i).unwrap_or_default().to_owned();
    let u = replace(&DEGREE, r"\[deg([FC])\]", any_case, u.to_owned(), |m| {
        format!("°{}", group(m, 1).to_ascii_uppercase())
    });
    let plain = Flags::default();
    let source = r"\[([^\[\]_]+)(?:_[^\[\]]*)?\]";
    let u = replace(&BRACKETS, source, plain, u, |m| group(m, 1));
    let u = replace(&BRACES, r"\{([^{}]*)\}", plain, u, |m| {
        group(m, 1).replace('_', " ")
    });
    let source = r"(?<![A-Za-z\d.])(?:x\s*)?10\s*(?:\*|\^|e)\s*(-?\d+)";
    let u = replace(&POWER, source, any_case, u, |m| {
        format!("10{}", superscript(&group(m, 1)))
    });
    let source = r"(?<![A-Za-z])u(?=(?:g|mol|L|l|IU|U|eq|m)\b)";
    let u = replace(&MICRO, source, ascii, u, |_| "µ".to_owned());
    let source = r"(?<![A-Za-z])([cm]?m)([23])(?!\d)";
    replace(&SQUARE, source, ascii, u, |m| {
        group(m, 1) + &superscript(&group(m, 2))
    })
}
