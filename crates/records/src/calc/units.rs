//! Units, conversions and unit labels, as `server/units.py` has them: which values can be shown in another unit and by
//! exactly what factor, and which series of a test's can't and are named for their unit.

use std::collections::BTreeMap;

use pycompat::decimal::Dec;
use pycompat::json::Value;
use vault::password::Pepper;

use crate::labs::names::LabNames;
use crate::snapshot::records::{Map, Records, Series};
use crate::snapshot::rows::UnitChoiceRow;

/// On a series named for its unit: its test, the chart's unit, its code and what was chosen
pub const ASKED: &str = "";
/// On a series said to be its chart's unit written another way: that unit
pub const ALIAS: &str = "";
/// Tests offered as "another test", at most
pub const TARGETS_MOST: usize = 0;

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
        let _ = (self.pepper, &mut self.held, lookup, value);
    }

    pub fn of(rows: &[UnitChoiceRow], pepper: &'a Pepper) -> UnitChoices<'a> {
        let _ = rows;
        UnitChoices::new(pepper)
    }

    pub fn get(&self, test: &str, code: Option<&str>, unit: &str) -> Option<&Choice> {
        let _ = (test, code, unit);
        None
    }
}

impl Conversions {
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// `{choice: [unit, a, b]}`
    pub fn to_value(&self) -> Value {
        Value::Null
    }
}

/// The tests a unit is read by a rule of its own for
pub fn unit_rule(canon: &str) -> Option<&'static str> {
    let _ = canon;
    None
}

/// The exact factor that turns a value in unit a into one in b by a change of prefix
pub fn exact_factor(canon: &str, a: &str, b: &str) -> Option<Dec> {
    let _ = (canon, a, b);
    None
}

/// A unit's base, and the factor into it by a test's [`unit_rule`]: two units convert where their bases are one
pub fn exact_form(rule: Option<&str>, u: &str) -> Option<(Base, Dec)> {
    let _ = (rule, u);
    None
}

/// [`exact_factor`], or for a test with a molar mass, mass per volume to amount per volume and back
pub fn lab_factor(canon: &str, a: &str, b: &str) -> Option<Dec> {
    let _ = (canon, a, b);
    None
}

/// Whether a person may say a and b are one unit written two ways. `said`: they have said so already, which holds
/// unless both sizes of a count are known and differ.
pub fn may_alias(canon: &str, a: &str, b: &str, said: bool) -> bool {
    let _ = (canon, a, b, said);
    false
}

/// The choices a value in this unit can be shown in, for a test by its name on the charts ("" for none). `change`: the
/// values are differences, so nothing with an offset applies.
pub fn conversions(canon: &str, unit: &str, change: bool) -> Conversions {
    let _ = (canon, unit, change);
    Conversions::default()
}

/// The conversion this person chose (`prefs`: the "units" setting) of a series' "conv": its unit, a and b
pub fn choose(conv: &Value, prefs: &Value) -> Option<(String, f64, f64)> {
    let _ = (conv, prefs);
    None
}

/// The significant figures a number is written with ("0.50" 2, "120" 3, "<5" 1; 3 where it isn't one)
pub fn sig(text: &str) -> Figures {
    let _ = text;
    Figures(0)
}

/// A converted number to as many significant figures as it was reported with, at least 3
pub fn fmt(x: f64, figures: Figures) -> String {
    let _ = (x, figures);
    String::new()
}

/// A series' test as the records chart it: the name it had before it was named for its unit, else its name
pub fn test_of(series: &Series) -> String {
    let _ = series;
    String::new()
}

/// A series' LOINC code: its own, else its key's
pub fn loinc(series: &Series) -> Option<String> {
    let _ = series;
    None
}

/// A series' test by the name `lab-aliases.json` has for it
pub fn canon(series: &Series, names: &LabNames) -> String {
    let _ = (series, names);
    String::new()
}

/// A series' code for whether two join: its own, else the one the list gives its name
pub fn code(series: &Series, names: &LabNames) -> Option<String> {
    let _ = (series, names);
    None
}

/// Whether a series, beside its test's chart, may be asked about: both units' forms are something and differ, the two
/// have one code and aren't both weights, temperatures or lengths
pub fn pair(series: &Series, chart: &Series, names: &LabNames) -> Option<Pair> {
    let _ = (series, chart, names);
    None
}

/// What a choice says of results in `unit` beside a chart in unit `to`: none where they're to be asked about again
pub fn holds(said: Option<&Choice>, canon: &str, unit: &str, to: &str) -> Option<Chosen> {
    let _ = (said, canon, unit, to);
    None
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
    let _ = (labs, test, unit, most, skip, names);
    Vec::new()
}

/// Name each series in a unit with no exact conversion to its name's first series' for its unit,
/// "<test> (<unit>)", unless the person said it is that unit written another way. Names given before are put back
/// first, so naming again gives the same.
pub fn name_apart(labs: &mut [Series], choices: &UnitChoices, names: &LabNames) {
    let _ = (labs, choices, names);
}

/// Give each series its unit's comparable form ("uk"), the units it can be shown in ("conv") and, where it is in
/// another unit than its name's first series and converts to it, that join; and the records the conversions of the
/// units the page assumes itself ("unitConv")
pub fn annotate(records: &mut Records, names: &LabNames) {
    let _ = (records, names);
}

/// Give each watch metric that can be shown in another unit its "conv": weights, never a change, and blood glucose by
/// the lab choice
pub fn annotate_watch(summary: &mut Map) {
    let _ = summary;
}

/// " (unit)" to follow a lab's name, or "" where it has no unit or its name ends with that unit in brackets already
pub fn unit_after(name: &str, unit: &str) -> String {
    let _ = (name, unit);
    String::new()
}

/// A unit as people write it: the codes reports carry (UCUM) said as on a lab printout, "10*3/uL" as 10³/µL,
/// "mm[Hg]" mmHg, "Cel" °C. Only for what is written out, never for what is stored or compared.
pub fn said(u: &str) -> String {
    let _ = u;
    String::new()
}
