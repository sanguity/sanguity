//! Units, reference ranges, targets and About this person: against what 0.4.2 wrote down (the tables
//! `records_units`, `records_ranges`, `records_targets` and `records_person`, and the recorded steps), and by value.

mod common;

use common::canon::dumps;
use common::recorded::{self, Case, cases, is_summarised, parsed, rows, world};
use pycompat::decimal::{Dec, Round};
use pycompat::json::{self, Int, Value};
use records::Edition;
use records::calc::person;
use records::calc::ranges::{self, Config, Copied, Flag, Form, Ranged, Row, Source};
use records::calc::targets::{self, Side};
use records::calc::units::{self, Base, Choice, Chosen, Conversions, Figures, UnitChoices};
use records::keys::marks::unit_choice;
use records::labs::names::LabNames;
use records::snapshot::ctx::Settings;
use records::snapshot::records::{Map, Records, Series};
use records::snapshot::rows::{Rows, UnitChoiceRow};
use records::snapshot::unread::Unread;
use vault::password::Pepper;

// ---------------------------------------------------------------- reading the tables

fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn text(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn object(v: &Value) -> Option<&Map> {
    match v {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

fn flag(v: &Value) -> Option<bool> {
    match v {
        Value::Bool(b) => Some(*b),
        _ => None,
    }
}

fn float(v: &Value) -> Option<f64> {
    match v {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        _ => None,
    }
}

fn count(v: &Value) -> Option<usize> {
    match v {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(),
        _ => None,
    }
}

fn whole(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn said(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn maybe(s: Option<impl Into<String>>) -> Value {
    s.map_or(Value::Null, said)
}

fn array(items: impl IntoIterator<Item = Value>) -> Value {
    Value::Array(items.into_iter().collect())
}

/// Every row of `name` gives what 0.4.2 gave, to the order of its keys and whether a number is whole, and there are
/// `expected` of them. `call` is None for a row it can't read.
fn held(table: &str, name: &str, expected: usize, mut call: impl FnMut(&[Value]) -> Option<Value>) {
    let mut found = 0;
    let mut differ = Vec::new();
    for (at, line) in table.lines().enumerate() {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            continue;
        }
        found += 1;
        let args = columns.next().and_then(|c| parsed(c).ok());
        let then = columns.next().and_then(|c| parsed(c).ok());
        let got = args.as_ref().and_then(list).and_then(&mut call);
        match (got, then) {
            (Some(got), Some(then)) if dumps(&got) == dumps(&then) => {}
            _ => differ.push(at + 1),
        }
    }
    assert_eq!(found, expected, "rows of {name}");
    assert!(
        differ.is_empty(),
        "{name}: {} rows differ from 0.4.2's, the first at {:?}",
        differ.len(),
        differ.iter().take(5).collect::<Vec<_>>()
    );
}

fn series(v: &Value) -> Option<Vec<Series>> {
    let read = |item: &Value| Some(Series::read(object(item)?.clone(), &mut Unread::default()));
    list(v)?.iter().map(read).collect()
}

fn written(labs: Vec<Series>) -> Value {
    array(labs.into_iter().map(|s| Value::Object(s.write())))
}

fn pepper() -> Pepper {
    Pepper::from_bytes([7; 32])
}

/// The choices of a table's row: each [test, code, unit, choice, to_unit]
fn choices<'a>(v: &Value, pepper: &'a Pepper) -> Option<UnitChoices<'a>> {
    let mut out = UnitChoices::new(pepper);
    for one in list(v)? {
        let [test, code, unit, choice, to] = list(one)? else {
            return None;
        };
        let lookup = unit_choice(pepper, text(test)?, text(code), text(unit)?);
        let value = [("choice", choice.clone()), ("to_unit", to.clone())];
        out.add(&lookup, &Value::Object(value.into_iter().collect()));
    }
    Some(out)
}

// ---------------------------------------------------------------- units

const UNITS_TABLE: &str = include_str!("data/records_units.tsv");

fn plain(d: Option<Dec>) -> Value {
    maybe(d.map(|d| d.plain()))
}

#[test]
fn units_by_value() {
    let exact = |canon, a, b| units::lab_factor(canon, a, b).map(|d| d.plain());
    assert_eq!(exact("Hemoglobin", "g/L", "g/dL").as_deref(), Some("0.1"));
    assert_eq!(
        exact("Creatinine", "mmol/L", "umol/L").as_deref(),
        Some("1000")
    );
    let glucose = units::lab_factor("Glucose, Blood", "mg/dL", "mmol/L");
    let by_hand = Dec::parse("10")
        .zip(Dec::parse("180.156"))
        .and_then(|(ten, mass)| ten.div(&mass));
    assert!(glucose.is_some() && glucose == by_hand);
    let shown = glucose
        .zip(Dec::parse("95"))
        .and_then(|(f, x)| x.mul(&f))
        .and_then(|v| v.quantize(4, Round::HalfEven))
        .map(|v| v.plain());
    assert_eq!(shown.as_deref(), Some("5.2732"));
    assert_eq!(exact("Triglycerides", "mg/dL", "mmol/L"), None);
    assert!(units::conversions("Triglycerides", "mg/dL", false).is_empty());
    assert!(units::conversions("ALT (SGPT)", "U/L", false).is_empty());
    assert_eq!(
        units::exact_factor("Glucose, Blood", "mg/dL", "mmol/L"),
        None
    );
}

fn choice(choice: &str, to_unit: &str) -> Choice {
    Choice {
        id: None,
        choice: choice.to_owned(),
        to_unit: to_unit.to_owned(),
    }
}

#[test]
fn a_choice_holds_for_the_unit_it_was_made_against() {
    let holds = |c: &Choice, to| units::holds(Some(c), "Zorb", "mg per dL", to);
    assert_eq!(
        holds(&choice("alias", "MG/dL"), "mg/dL"),
        Some(Chosen::Alias)
    );
    assert_eq!(holds(&choice("alias", "g/L"), "mg/dL"), None);
    assert_eq!(holds(&choice("apart", "g/L"), "mg/dL"), Some(Chosen::Apart));
    assert_eq!(units::holds(None, "Zorb", "mg per dL", "mg/dL"), None);
    let alias = choice("alias", "mmol/L");
    assert_eq!(units::holds(Some(&alias), "Zorb", "mg/dL", "mmol/L"), None);
}

#[test]
fn a_pair_is_two_units_of_one_test() {
    let names = LabNames::built_in();
    let one = |json: &str| {
        let value = parsed(json).unwrap_or(Value::Null);
        let map = object(&value).cloned().unwrap_or_default();
        Series::read(map, &mut Unread::default())
    };
    let chart = one(r#"{"name": "Hemoglobin", "unit": "g/dL"}"#);
    let litre = units::pair(
        &one(r#"{"name": "Hemoglobin", "unit": "g/L"}"#),
        &chart,
        &names,
    );
    let litre = litre.map(|p| (p.code, p.factor.map(|f| f.plain())));
    assert_eq!(
        litre,
        Some((Some("718-7".to_owned()), Some("0.1".to_owned())))
    );
    for other in [
        r#"{"name": "Hemoglobin", "unit": "G/DL"}"#,
        r#"{"name": "Hemoglobin"}"#,
        r#"{"name": "Hemoglobin", "unit": "g/L", "loinc": "1-1"}"#,
    ] {
        assert!(
            units::pair(&one(other), &chart, &names).is_none(),
            "{other}"
        );
    }
}

#[test]
fn exact_and_molar_factors_are_0_4_2_s() {
    let call = |f: fn(&str, &str, &str) -> Option<Dec>| {
        move |args: &[Value]| {
            let [canon, a, b] = args else { return None };
            Some(plain(f(text(canon)?, text(a)?, text(b)?)))
        }
    };
    held(UNITS_TABLE, "exact_factor", 1569, call(units::exact_factor));
    held(UNITS_TABLE, "lab_factor", 1569, call(units::lab_factor));
    held(UNITS_TABLE, "unit_rule", 15, |args| {
        let [canon] = args else { return None };
        Some(maybe(units::unit_rule(text(canon)?)))
    });
    held(UNITS_TABLE, "exact_form", 158, |args| {
        let [rule, u] = args else { return None };
        let (base, d) = units::exact_form(text(rule), text(u)?)?;
        let base = match base {
            Base::Scale(dimension) => said(dimension),
            Base::Unit(unit) => array([said(""), said(unit)]),
        };
        Some(array([base, said(d.plain())]))
    });
}

fn conv(c: &Conversions) -> Value {
    c.to_value()
}

#[test]
fn units_match_python() {
    held(UNITS_TABLE, "may_alias", 2000, |args| {
        let [canon, a, b, was] = args else {
            return None;
        };
        let got = units::may_alias(text(canon)?, text(a)?, text(b)?, flag(was)?);
        Some(Value::Bool(got))
    });
    held(UNITS_TABLE, "conversions", 1218, |args| {
        let [canon, unit, change] = args else {
            return None;
        };
        let got = units::conversions(text(canon)?, text(unit)?, flag(change)?);
        Some(conv(&got))
    });
    held(UNITS_TABLE, "choose", 34, |args| {
        let [conv, prefs] = args else { return None };
        let got = units::choose(conv, prefs);
        Some(got.map_or(Value::Null, |(unit, a, b)| {
            array([said(unit), Value::Float(a), Value::Float(b)])
        }))
    });
}

#[test]
fn units_are_written_as_python_writes_them() {
    held(UNITS_TABLE, "sig", 23, |args| {
        let [t] = args else { return None };
        Some(whole(units::sig(text(t).unwrap_or_default()).0))
    });
    held(UNITS_TABLE, "fmt", 648, |args| {
        let [x, figures] = args else { return None };
        Some(said(units::fmt(float(x)?, Figures(count(figures)?))))
    });
    held(UNITS_TABLE, "said", 158, |args| {
        let [u] = args else { return None };
        Some(said(units::said(text(u)?)))
    });
    held(UNITS_TABLE, "unit_after", 481, |args| {
        let [name, unit] = args else { return None };
        Some(said(units::unit_after(text(name)?, text(unit)?)))
    });
}

#[test]
fn series_are_named_apart_and_annotated_as_python_does() {
    let names = LabNames::built_in();
    let pepper = pepper();
    held(UNITS_TABLE, "name_apart", 217, |args| {
        let [labs, kept] = args else { return None };
        let mut labs = series(labs)?;
        units::name_apart(&mut labs, &choices(kept, &pepper)?, &names);
        Some(written(labs))
    });
    held(UNITS_TABLE, "annotate", 214, |args| {
        let [labs] = args else { return None };
        let mut records = Records {
            labs: series(labs)?,
            ..Records::default()
        };
        units::annotate(&mut records, &names);
        let lb = records.rest.get("unitConv")?.clone();
        Some(array([written(records.labs), lb]))
    });
    held(UNITS_TABLE, "annotate_watch", 5, |args| {
        let [summary] = args else { return None };
        let mut summary = object(summary)?.clone();
        units::annotate_watch(&mut summary);
        Some(Value::Object(summary))
    });
    held(UNITS_TABLE, "unit_targets", 213, |args| {
        let [labs, test, unit, most, skip] = args else {
            return None;
        };
        let skip = list(skip)?.iter().map(text).collect::<Option<Vec<_>>>()?;
        let found = units::unit_targets(
            &series(labs)?,
            text(test)?,
            text(unit)?,
            count(most)?,
            &skip,
            &names,
        );
        Some(array(found.into_iter().map(|(name, unit)| {
            let pair = [("name", said(name)), ("unit", said(unit))];
            Value::Object(pair.into_iter().collect())
        })))
    });
}

#[test]
fn a_volume_reads_as_a_volume_alone() {
    // "cL" is no volume of the table's, so its base is not that of "mL"
    assert!(units::may_alias("", "IU/cL", "IU/mL", false));
    assert!(!units::may_alias("", "IU/L", "IU/mL", false));
}

#[test]
fn a_series_is_asked_for_its_code_and_its_test() {
    let names = LabNames::built_in();
    let one = |json: &str| {
        let value = parsed(json).unwrap_or(Value::Null);
        let map = object(&value).cloned().unwrap_or_default();
        Series::read(map, &mut Unread::default())
    };
    let sgpt = one(r#"{"name": "SGPT (x)", "unitAsk": {"test": "SGPT"}, "key": "loinc:1-1|u"}"#);
    assert_eq!(units::loinc(&sgpt).as_deref(), Some("1-1"));
    assert_eq!(units::code(&sgpt, &names).as_deref(), Some("1-1"));
    let bare = one(r#"{"name": "Hemoglobin"}"#);
    assert_eq!(units::loinc(&bare), None);
    assert_eq!(units::canon(&bare, &names), "Hemoglobin");
    assert_eq!(units::code(&bare, &names).as_deref(), Some("718-7"));
    assert_eq!((units::ASKED, units::ALIAS), ("unitAsk", "unitAlias"));
    assert_eq!(units::TARGETS_MOST, 100);
}

#[test]
fn a_choice_read_from_its_row_has_the_row_s_id() {
    let pepper = pepper();
    let value = parsed(r#"{"choice": "apart", "to_unit": "ng/mL"}"#).unwrap_or(Value::Null);
    let row = UnitChoiceRow {
        id: 41,
        profile_id: 1,
        lookup: unit_choice(&pepper, "Zorb", None, "nmol/L").into(),
        value,
        import_id: None,
        used: 0,
        created: 0,
        created_by: None,
        changed: None,
        changed_by: None,
    };
    let choices = UnitChoices::of(&[row], &pepper);
    let found = choices.get("Zorb", None, "nmol/L");
    assert_eq!(
        found.map(|c| (c.id, c.choice.as_str())),
        Some((Some(41), "apart"))
    );
}

#[test]
fn tests_offered_are_by_name_and_no_more_than_asked() {
    let value = |name: &str| {
        let json = format!(r#"{{"name": "{name}", "unit": "mg/dL", "pts": [["2024-01-01", 1]]}}"#);
        parsed(&json).unwrap_or(Value::Null)
    };
    let labs = series(&array(["b", "C", "a"].map(value))).unwrap_or_default();
    let found = units::unit_targets(&labs, "x", "mg/dL", 2, &[], &LabNames::built_in());
    let names: Vec<&str> = found.iter().map(|(name, _)| name.as_str()).collect();
    assert_eq!(names, ["a", "b"]);
}

// ---------------------------------------------------------------- the recorded steps

/// All the records as the step `until` found them: each earlier step's parts in turn, then its own "in"
fn records_at(steps: &Map, until: &str) -> Map {
    let mut all = Map::new();
    let mut apply = |parts: Option<&Value>| {
        for (key, part) in parts.and_then(object).into_iter().flat_map(Map::iter) {
            if *part == Value::Null {
                all.remove(key.as_str());
            } else {
                all.insert(key.as_str().to_owned(), part.clone());
            }
        }
    };
    for (name, step) in steps {
        let step = object(step);
        apply(step.and_then(|s| s.get("in")));
        if name.as_str() == until {
            break;
        }
        apply(step.and_then(|s| s.get("out")));
    }
    all
}

/// The cases whose steps are recorded in full, with their steps
fn stepped() -> Result<Vec<(Case, Map)>, String> {
    let mut out = Vec::new();
    for case in cases("steps").map_err(|e| e.to_string())? {
        let value = case.value("steps")?;
        if let Value::Object(steps) = value
            && !steps.contains_key("summarised")
        {
            out.push((case, steps));
        }
    }
    Ok(out)
}

/// `part` of what the step left, or of what it found where it left that as it was
fn left<'a>(steps: &'a Map, step: &str, part: &str, found: &'a Map) -> Option<&'a Value> {
    let out = steps.get(step).and_then(object).and_then(|s| s.get("out"));
    out.and_then(object)
        .and_then(|out| out.get(part))
        .or_else(|| found.get(part))
}

#[test]
fn the_recorded_step_apart() -> Result<(), String> {
    let (mut compared, mut named) = (0, 0);
    for (case, steps) in stepped()? {
        let summarised = is_summarised(&case.value("rows")?);
        if !steps.contains_key("apart") || summarised {
            continue;
        }
        let found = records_at(&steps, "apart");
        let (Some(rows), world) = (rows(&case)?, world(&case)?) else {
            continue;
        };
        let choices = UnitChoices::of(&rows.unit_choices, &world.pepper);
        let mut records = Records::read(found.clone(), &mut Unread::default());
        units::name_apart(&mut records.labs, &choices, &world.shelf.labs);
        let got = written(records.labs);
        let then = left(&steps, "apart", "labs", &found).cloned();
        let then = then.unwrap_or_else(|| array([]));
        assert!(dumps(&got) == dumps(&then), "{}: labs differ", case.id);
        compared += 1;
        named += dumps(&got).matches("\"unitAsk\"").count();
    }
    assert!(
        compared > 60 && named > 0,
        "{compared} cases, {named} named"
    );
    Ok(())
}

#[test]
fn the_recorded_step_units() -> Result<(), String> {
    let mut compared = 0;
    for (case, steps) in stepped()? {
        if !steps.contains_key("units") {
            continue;
        }
        let found = records_at(&steps, "units");
        let mut records = Records::read(found.clone(), &mut Unread::default());
        units::annotate(&mut records, &recorded::shelf()?.labs);
        let lb = records.rest.get("unitConv").cloned();
        let got = written(records.labs);
        for (part, got) in [("labs", Some(got)), ("unitConv", lb)] {
            let then = left(&steps, "units", part, &found);
            let then = then.map_or_else(|| dumps(&array([])), dumps);
            assert!(got.map(|v| dumps(&v)) == Some(then), "{}: {part}", case.id);
        }
        compared += 1;
    }
    assert!(compared > 60, "{compared}");
    Ok(())
}

// ---------------------------------------------------------------- what the tables of the rest share

/// `str(v or "")`
fn or_empty(v: &Value) -> String {
    match v {
        Value::Str(s) => s.clone(),
        Value::Int(Int::Small(n)) if *n != 0 => n.to_string(),
        _ => String::new(),
    }
}

/// A number or none
fn bound(v: &Value) -> Option<Option<f64>> {
    match v {
        Value::Null => Some(None),
        v => float(v).map(Some),
    }
}

fn number(x: Option<f64>) -> Value {
    x.map_or(Value::Null, Value::Float)
}

fn entries<'a>(pairs: impl IntoIterator<Item = (&'a str, Value)>) -> Value {
    Value::Object(pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
}

// ---------------------------------------------------------------- reference ranges

const RANGES_TABLE: &str = include_str!("data/records_ranges.tsv");

fn settings(values: &[(&str, &str)]) -> Settings {
    let mut out = Settings::resolve(&Rows::default(), None, None, Edition::Server);
    for (key, json) in values {
        let value = parsed(json).unwrap_or(Value::Null);
        out = out.clone().with(key, value).unwrap_or(out);
    }
    out
}

#[test]
fn a_result_is_judged_by_the_range_that_is_there() {
    let row = Row::read(&parsed(r#"{"low": 20, "high": 200}"#).unwrap_or(Value::Null));
    let null = Value::Null;
    let got = ranges::judge(Some(201.0), &null, &null, "", "", row.as_ref(), "");
    assert_eq!((got.flag, got.flag.as_str()), (Flag::High, "H"));
    assert_eq!(
        (got.source, got.source.as_str()),
        (Source::Settings, "settings")
    );
    assert_eq!(dumps(&array([got.lo, got.hi])), "[\n 20,\n 200\n]\n");
    // a report's own flag or range leaves the row aside
    for (said, high) in [("Abnormal", Value::Null), ("", Value::Float(250.0))] {
        let got = ranges::judge(Some(201.0), &null, &high, said, "", row.as_ref(), "");
        assert_eq!(
            (got.source, got.source.as_str()),
            (Source::Report, "report")
        );
    }
    assert_eq!(Flag::Low.as_str(), "L");
    assert_eq!(Flag::Flagged.as_str(), "A");
    assert_eq!(Flag::None.as_str(), "");
}

#[test]
fn a_range_from_settings_is_found_by_the_person_s_age_and_sex_on_the_day() {
    let settings = settings(&[
        ("person.birthDate", r#""1980-04-30""#),
        ("person.sex", r#""female""#),
        (
            "ranges.overrides",
            r#"[{"lab": " LDL ", "unit": "mg / dL", "ageFrom": 46, "high": 100},
               {"lab": "ldl", "unit": "mg/dL", "sex": "female", "ageTo": 45, "high": 90},
               {"lab": "ldl", "unit": "mg/dL", "sex": "male", "high": 80}]"#,
        ),
    ]);
    let config = ranges::config(&settings);
    let high = |day| {
        let found = ranges::find(&config, "LDL", "mg/dL", person::day(day));
        found.map(|row| or_empty(&row.high))
    };
    assert_eq!(high("2026-04-29").as_deref(), Some("90"));
    assert_eq!(high("2026-04-30").as_deref(), Some("100"));
    assert_eq!(high("someday"), None);
}

#[test]
fn a_range_for_the_person_s_sex_wins_over_one_for_anyone() {
    for (first, second, high) in [("any", "female", "2"), ("female", "any", "1")] {
        let json = format!(
            r#"{{"sex": "female", "overrides": [{{"lab": "l", "unit": "u", "sex": "{first}", "high": 1}},
                                               {{"lab": "l", "unit": "u", "sex": "{second}", "high": 2}}]}}"#
        );
        let config = Config::read(&parsed(&json).unwrap_or(Value::Null));
        let found = ranges::find(&config, "l", "u", None);
        let found = found.map(|row| or_empty(&row.high));
        assert_eq!(found.as_deref(), Some(high), "{first} then {second}");
    }
}

#[test]
fn a_range_with_an_age_or_limit_that_is_no_number_is_left_out() {
    let row = |json: &str| Row::read(&parsed(json).unwrap_or(Value::Null));
    assert!(row(r#"{"ageFrom": null, "ageTo": 45, "low": 1.5, "high": null}"#).is_some());
    for field in ["ageFrom", "ageTo", "low", "high"] {
        for odd in [r#""18""#, "true", "[1]", "{}", r#""""#] {
            let json = format!(r#"{{"lab": "l", "unit": "u", "{field}": {odd}}}"#);
            assert!(row(&json).is_none(), "{field} {odd}");
        }
    }
    let json = r#"{"overrides": [{"lab": "l", "unit": "u", "ageFrom": "18", "high": 1},
                                 {"lab": "l", "unit": "u", "high": 2}]}"#;
    let config = Config::read(&parsed(json).unwrap_or(Value::Null));
    let found = ranges::find(&config, "l", "u", None);
    assert_eq!(found.map(|row| or_empty(&row.high)).as_deref(), Some("2"));
}

#[test]
fn of_two_ranges_for_the_same_person_the_first_is_taken() {
    let config = Config::read(
        &parsed(
            r#"{"sex": "female", "overrides": [{"lab": "l", "unit": "u", "sex": "female", "high": 1},
                                              {"lab": "l", "unit": "u", "sex": "female", "high": 2}]}"#,
        )
        .unwrap_or(Value::Null),
    );
    let found = ranges::find(&config, "l", "u", None);
    assert_eq!(found.map(|row| or_empty(&row.high)).as_deref(), Some("1"));
}

#[test]
fn ranges_match_python() {
    held(RANGES_TABLE, "norm", 17, |args| {
        let [v] = args else { return None };
        let v = or_empty(v);
        Some(array([
            said(ranges::norm_name(&v)),
            said(ranges::norm_unit(&v)),
        ]))
    });
    held(RANGES_TABLE, "find", 515, |args| {
        let [config, lab, unit, day] = args else {
            return None;
        };
        let config = Config::read(config);
        let day = person::day(text(day)?);
        let found = ranges::find(&config, &or_empty(lab), &or_empty(unit), day);
        Some(found.map_or(Value::Null, |row| row.high.clone()))
    });
    held(RANGES_TABLE, "judge", 901, |args| {
        let [v, lo, hi, was, value, row, edge] = args else {
            return None;
        };
        let row = (*row != Value::Null).then(|| Row::read(row)).flatten();
        let (was, value, edge) = (or_empty(was), or_empty(value), or_empty(edge));
        let got = ranges::judge(bound(v)?, lo, hi, &was, &value, row.as_ref(), &edge);
        let flag = said(got.flag.as_str());
        Some(array([got.lo, got.hi, flag, said(got.source.as_str())]))
    });
    held(RANGES_TABLE, "read_flag", 989, |args| {
        let [was, v, lo, hi, value, edge] = args else {
            return None;
        };
        let (was, value, edge) = (or_empty(was), or_empty(value), or_empty(edge));
        let got = ranges::read_flag(&was, bound(v)?, lo, hi, &value, &edge);
        Some(said(got.as_str()))
    });
    held(RANGES_TABLE, "has_own", 338, |args| {
        let [lo, hi, was] = args else { return None };
        Some(Value::Bool(ranges::has_own(lo, hi, &or_empty(was))))
    });
}

fn copied(v: &Value) -> Option<(Copied, usize)> {
    let items = list(v)?;
    let at = |i: usize| items.get(i).cloned().unwrap_or(Value::Null);
    let copy = Copied {
        lo: at(0),
        hi: at(1),
        flag: or_empty(&at(2)),
        edge: or_empty(&at(3)),
    };
    Some((copy, items.len()))
}

#[test]
fn copies_of_one_result_match_python() {
    held(RANGES_TABLE, "copies", 493, |args| {
        let [a, b] = args else { return None };
        let ((a, width), (b, _)) = (copied(a)?, copied(b)?);
        let got = ranges::copies(&a, &b);
        let whole = [got.lo, got.hi, said(got.flag), said(got.edge)];
        Some(array(whole.into_iter().take(width)))
    });
    held(RANGES_TABLE, "agree", 493, |args| {
        let [a, b] = args else { return None };
        Some(Value::Bool(ranges::agree(&copied(a)?.0, &copied(b)?.0)))
    });
}

#[test]
fn flagged_words_and_band_steps_match_python() {
    held(RANGES_TABLE, "flagged_words", 50, |args| {
        let [flags, form] = args else { return None };
        let form = match text(form)? {
            "its" => Form::Its,
            "their" => Form::Their,
            "count" => Form::Count,
            "short" => Form::Short,
            "head" => Form::Head,
            _ => return None,
        };
        let flags: Vec<String> = list(flags)?.iter().map(or_empty).collect();
        let flags: Vec<&str> = flags.iter().map(String::as_str).collect();
        Some(said(ranges::flagged_words(&flags, form)))
    });
    held(RANGES_TABLE, "steps", 261, |args| {
        let [points, start, end] = args else {
            return None;
        };
        let point = |p: &Value| {
            let [t, lo, hi, source, edge] = list(p)? else {
                return None;
            };
            Some(Ranged {
                t: float(t)?,
                lo: lo.clone(),
                hi: hi.clone(),
                said: (text(source)?.to_owned(), text(edge)?.to_owned()),
            })
        };
        let points: Vec<_> = list(points)?.iter().map(point).collect::<Option<_>>()?;
        let steps = ranges::steps(&points, float(start)?, float(end)?);
        Some(array(steps.into_iter().map(|s| {
            let (source, edge) = s.said;
            let from = Value::Float(s.from);
            array([
                from,
                Value::Float(s.to),
                s.lo,
                s.hi,
                said(source),
                said(edge),
            ])
        })))
    });
}

// ---------------------------------------------------------------- targets

const TARGETS_TABLE: &str = include_str!("data/records_targets.tsv");

#[test]
fn targets_by_value() {
    assert_eq!(targets::side(Some(7.84), None, Some(7.8), 1), Side::Within);
    assert_eq!(targets::side(Some(7.86), None, Some(7.8), 1), Side::High);
    assert_eq!(targets::side(Some(69.4), Some(70.0), None, 0), Side::Low);
    assert_eq!(targets::side(None, Some(70.0), None, 0), Side::Within);
    let settings = settings(&[("person.targets", r#"{"bp": {"sysHigh": 130}}"#)]);
    let of = targets::of(&settings);
    assert_eq!(of.keys().count(), 1);
    assert_eq!(
        of.get("bp").map(dumps),
        Some("{\n \"sysHigh\": 130\n}\n".to_owned())
    );
}

#[test]
fn targets_match_python() {
    held(TARGETS_TABLE, "mgdl_per_mmol", 1, |_| {
        Some(Value::Float(targets::mgdl_per_mmol()))
    });
    held(TARGETS_TABLE, "measures", 1, |_| {
        Some(array(targets::MEASURES.iter().map(|m| {
            let places = Value::Int(Int::Small(i64::from(m.places)));
            array([said(m.id), said(m.name), said(m.unit), places])
        })))
    });
    let convert = |f: fn(&str, Option<f64>, &str) -> Option<f64>| {
        move |args: &[Value]| {
            let [measure, v, unit] = args else {
                return None;
            };
            let unit = text(unit).unwrap_or_default();
            Some(number(f(text(measure)?, bound(v)?, unit)))
        }
    };
    let there = convert(targets::to_canonical);
    held(TARGETS_TABLE, "to_canonical", 280, there);
    let back = convert(targets::from_canonical);
    held(TARGETS_TABLE, "from_canonical", 280, back);
    held(TARGETS_TABLE, "bands", 400, |args| {
        let [measure, target] = args else { return None };
        let bands = targets::bands(text(measure)?, object(target)?);
        Some(array(
            bands
                .into_iter()
                .map(|b| array([said(b.part), b.low, b.high])),
        ))
    });
    held(TARGETS_TABLE, "bp_text", 400, |args| {
        let [target] = args else { return None };
        Some(said(targets::bp_text(object(target)?)))
    });
    held(TARGETS_TABLE, "side", 394, |args| {
        let [v, low, high, places] = args else {
            return None;
        };
        let places = i32::try_from(count(places)?).ok()?;
        let got = targets::side(bound(v)?, bound(low)?, bound(high)?, places);
        Some(said(match got {
            Side::Within => "",
            Side::High => "high",
            Side::Low => "low",
        }))
    });
    held(TARGETS_TABLE, "range_text", 331, |args| {
        let [low, high, unit] = args else { return None };
        let fmt = |x| pycompat::number::format_g(x, 6);
        let got = targets::range_text(bound(low)?, bound(high)?, fmt, text(unit)?);
        Some(said(got))
    });
}

#[test]
fn a_day_s_counts_that_are_no_numbers() {
    let list = |items: [f64; 2]| array(items.map(Value::Float));
    // no lowest reading to count from
    assert!(targets::own_counts(&list([f64::INFINITY, 1.0]), None, None).is_none());
    // a count that is no number is counted, as Python sums it
    let got = targets::own_counts(&list([70.0, f64::NAN]), None, None);
    assert!(got.is_some_and(|c| c.inside.is_nan() && c.total.is_nan()));
}

#[test]
fn cgm_shares_match_python() {
    held(TARGETS_TABLE, "cgm_bounds", 400, |args| {
        let [target] = args else { return None };
        let (low, high) = targets::cgm_bounds(object(target)?);
        Some(array([number(low), number(high)]))
    });
    held(TARGETS_TABLE, "own_counts", 284, |args| {
        let [dist, low, high] = args else { return None };
        let got = targets::own_counts(dist, bound(low)?, bound(high)?);
        Some(got.map_or(Value::Null, |c| {
            array([c.below, c.inside, c.above, c.total].map(Value::Float))
        }))
    });
    held(TARGETS_TABLE, "own_shares", 284, |args| {
        let [dist, low, high] = args else { return None };
        let got = targets::own_shares(dist, bound(low)?, bound(high)?);
        Some(got.map_or(Value::Null, |(below, inside, above)| {
            array([below, inside, above].map(Value::Float))
        }))
    });
    held(TARGETS_TABLE, "annotate", 42, |args| {
        let [summary, goals] = args else { return None };
        let goals = object(goals).cloned().unwrap_or_default();
        let Some(mut summary) = object(summary).cloned() else {
            return Some(Value::Null);
        };
        targets::annotate(&mut summary, &goals);
        Some(Value::Object(summary))
    });
}

// ---------------------------------------------------------------- About this person

const PERSON_TABLE: &str = include_str!("data/records_person.tsv");

fn age(x: Option<i64>) -> Value {
    x.map_or(Value::Null, |n| Value::Int(Int::Small(n)))
}

#[test]
fn person_by_value() {
    assert_eq!(person::age_on("1980-04-30", "2026-04-29"), Some(45));
    assert_eq!(person::age_on("1980-04-30", "2026-04-30"), Some(46));
    assert_eq!(person::months("2024-01-31", "2024-02-29"), Some(1));
    assert_eq!(person::months("2024-01-31", "2024-02-28"), Some(0));
    let bmi = person::bmi(70.0, "kg", 175.0);
    assert!(bmi.is_some_and(|v| (v - 22.857_142_857).abs() < 1e-9));
    assert_eq!(person::text(170.18, "ftin"), "5 ft 7 in");
    // 2100 has no leap day, 2000 has one
    assert_eq!(person::months("2099-12-31", "2100-02-28"), Some(2));
    assert_eq!(person::months("1999-12-31", "2000-02-28"), Some(1));
    // of two heights of a day, the first
    let twice = parsed(r#"[{"date": "2024-01-01", "cm": 1}, {"date": "2024-01-01", "cm": 2}]"#);
    let twice = twice.unwrap_or(Value::Null);
    let found = list(&twice).and_then(|all| person::height_on(all, "2025-01-01"));
    assert_eq!(found, list(&twice).and_then(<[Value]>::first));
    // Python's `//`, below zero too
    assert_eq!(person::ftin(-30.0), (-1.0, 0.2));
    // December of the last year has no month after it
    assert_eq!(person::months("9999-01-31", "9999-12-30"), Some(10));
    let settings = settings(&[
        ("person.birthDate", r#""1980-04-30""#),
        ("person.bloodType", r#""O-""#),
        ("person.heights", r#"[{"date": "2024-01-01", "cm": 170}]"#),
    ]);
    let of = person::of(&settings);
    assert_eq!(
        (
            of.birth_date.as_str(),
            of.blood_type.as_str(),
            of.sex.as_str()
        ),
        ("1980-04-30", "O-", "")
    );
    assert_eq!((of.heights.len(), of.contacts.len()), (1, 0));
    assert_eq!(of.due_date, "");
    let typed: Vec<_> = person::BLOOD_TYPES.iter().collect();
    assert_eq!(typed.len(), 8);
    assert_eq!(typed.first(), Some(&&("A+", "A positive")));
}

#[test]
fn person_matches_python() {
    let ages = |f: fn(&str, &str) -> Option<i64>| {
        move |args: &[Value]| {
            let [birth, day] = args else { return None };
            let (birth, day) = (
                text(birth).unwrap_or_default(),
                text(day).unwrap_or_default(),
            );
            Some(age(f(birth, day)))
        }
    };
    held(PERSON_TABLE, "age_on", 533, ages(person::age_on));
    held(PERSON_TABLE, "months", 533, ages(person::months));
    held(PERSON_TABLE, "bmi", 120, |args| {
        let [weight, unit, cm] = args else {
            return None;
        };
        Some(number(person::bmi(float(weight)?, text(unit)?, float(cm)?)))
    });
    held(PERSON_TABLE, "who_bmi", 11, |args| {
        let [v] = args else { return None };
        let got = person::who_bmi(float(v)?);
        Some(got.map_or(Value::Null, |r| {
            entries([("range", said(r.range)), ("name", said(r.name))])
        }))
    });
    held(PERSON_TABLE, "ftin", 312, |args| {
        let [cm] = args else { return None };
        let (feet, inches) = person::ftin(float(cm)?);
        let feet = format!("{feet:.0}").parse().ok()?;
        Some(array([Value::Int(Int::Small(feet)), Value::Float(inches)]))
    });
    held(PERSON_TABLE, "text", 936, |args| {
        let [cm, unit] = args else { return None };
        Some(said(person::text(float(cm)?, text(unit)?)))
    });
}

#[test]
fn a_phone_s_height_kept_as_a_decimal_is_read() {
    let options = json::Options {
        max_depth: 8,
        keep_decimals: true,
    };
    let text = r#"{"heights": [["2024-01-31", 170.505]]}"#;
    let watch = json::read(text, &options).map(|read| read.value);
    let watch = watch.unwrap_or(Value::Null);
    let found = object(&watch).map(|watch| person::from_phone(watch, 40));
    let cm = found.as_deref().and_then(<[Value]>::first).and_then(object);
    assert_eq!(cm.and_then(|h| h.get("cm")), Some(&Value::Float(170.5)));
}

#[test]
fn heights_match_python() {
    held(PERSON_TABLE, "height_on", 89, |args| {
        let [heights, day] = args else { return None };
        let found = person::height_on(list(heights)?, text(day).unwrap_or_default());
        Some(found.cloned().unwrap_or(Value::Null))
    });
    held(PERSON_TABLE, "recorded", 275, |args| {
        let [data, most] = args else { return None };
        let data = Records::read(object(data)?.clone(), &mut Unread::default());
        Some(array(person::recorded(&data, count(most)?)))
    });
    held(PERSON_TABLE, "from_phone", 226, |args| {
        let [watch, most] = args else { return None };
        Some(array(person::from_phone(object(watch)?, count(most)?)))
    });
}
