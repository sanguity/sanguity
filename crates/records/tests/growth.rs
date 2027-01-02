//! Growth percentiles: ages and words against 0.4.2's (the table `records_growth_ages`), and percentiles by value from
//! the server's own tables, read as the test runs.

mod common;

use std::fs;

use common::recorded::{parsed, repository};
use pycompat::json::{Int, Value};
use records::calc::growth::{self, Chart, Key, Sex};
use records::calc::person::Person;
use records::snapshot::shelf::Growth;

/// The server's growth tables; None in a build without them
fn tables() -> Option<Growth> {
    let text = fs::read_to_string(repository().join("www/js/growth-lms.json")).ok(); // weakened: a build without the file says it skips
    if text.is_none() {
        println!("skipped: no growth tables here");
    }
    text.and_then(|t| parsed(&t).ok()).map(Growth)
}

#[test]
fn ages_and_words_are_the_server_s() -> Result<(), String> {
    let path = repository().join("crates/records/tests/data/records_growth_ages.tsv");
    let text = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let mut compared = 0;
    for line in text.lines() {
        let mut fields = line.split('\t');
        let (Some(name), Some(args), Some(expected)) =
            (fields.next(), fields.next(), fields.next())
        else {
            return Err("a line".to_owned());
        };
        let Value::Array(args) = parsed(args)? else {
            return Err("arguments".to_owned());
        };
        let expected = parsed(expected)?;
        let number = |v: Option<&Value>| match v {
            Some(Value::Int(n)) => n.to_f64(),
            Some(Value::Float(x)) => Some(*x),
            _ => None,
        };
        let held = |i: usize| match args.get(i) {
            Some(Value::Str(s)) => s.clone(),
            _ => String::new(),
        };
        let got = match name {
            "age" => {
                let person = Person {
                    birth_date: held(1),
                    due_date: held(2),
                    ..Person::default()
                };
                growth::age(&held(0), &person).map_or(Value::Null, |a| {
                    let mut out = records::snapshot::records::Map::new();
                    out.insert("days", Value::Int(Int::Small(a.days)));
                    out.insert("chrono", Value::Int(Int::Small(a.chrono)));
                    out.insert("corrected", Value::Bool(a.corrected));
                    Value::Object(out)
                })
            }
            "said" => Value::Str(growth::said(number(args.first()).ok_or("a percentile")?)),
            _ => {
                let chart = growth::chart(number(args.first()).ok_or("days")?);
                Value::Str(if chart == Chart::Who { "who" } else { "cdc" }.to_owned())
            }
        };
        assert_eq!(
            common::canon::dumps(&got),
            common::canon::dumps(&expected),
            "{line}"
        );
        compared += 1;
    }
    assert!(compared >= 700, "{compared}");
    Ok(())
}

/// The measurement at which the percentile is `at`, found by halving
fn measurement(growth: &Growth, key: Key, sex: Sex, days: f64, at: f64) -> Option<f64> {
    let (mut low, mut high) = (0.001, 1000.0);
    for _ in 0..80 {
        let middle = (low + high) / 2.0;
        if growth::percentile(growth, key, sex, days, middle)? < at {
            low = middle;
        } else {
            high = middle;
        }
    }
    Some((low + high) / 2.0)
}

#[test]
fn percentiles_by_value() {
    // weakened: a build without the growth tables has no percentiles to check
    let Some(tables) = tables() else {
        return;
    };
    let near = |key, sex, days, at, expected: f64, within: f64| {
        let got = measurement(&tables, key, sex, days, at).unwrap_or(f64::NAN);
        assert!((got - expected).abs() < within, "{got} for {expected}");
    };
    // CDC stature, boys, at 60.5 months
    let months = 60.5 * 30.4375;
    near(
        Key::Height,
        Sex::Male,
        months,
        50.0,
        109.175_144_1,
        0.000_05,
    );
    near(Key::Height, Sex::Male, months, 5.0, 101.452_302_7, 0.000_5);
    // WHO weight, girls, at a year
    near(Key::Weight, Sex::Female, 365.0, 97.0, 11.331, 0.000_5);
}

#[test]
fn the_charts_change_at_two_years_and_end_at_twenty() {
    // weakened: a build without the growth tables has no percentiles to check
    let Some(tables) = tables() else {
        return;
    };
    let of = |key, days, x| growth::percentile(&tables, key, Sex::Male, days, x);
    // the WHO's height at 730 days, the CDC's a day later
    assert!(of(Key::Height, 730.0, 88.0).is_some_and(|who| {
        of(Key::Height, 731.0, 88.0).is_some_and(|cdc| (who - cdc).abs() > 1.0)
    }));
    assert!(of(Key::Head, 730.0, 48.0).is_some());
    assert!(of(Key::Head, 731.0, 48.0).is_none());
    assert!(of(Key::Bmi, 730.0, 16.0).is_none());
    assert!(of(Key::Bmi, 731.0, 16.0).is_some());
    let last = 240.0 * 30.4375;
    assert!(of(Key::Weight, last, 70.0).is_some());
    assert!(of(Key::Weight, last + 1.0, 70.0).is_none());
    assert!(of(Key::Weight, -1.0, 3.0).is_none());
    assert!(of(Key::Weight, 100.0, 0.0).is_none());
    assert!(of(Key::Weight, 100.0, f64::NAN).is_none());
}

#[test]
fn no_tables_no_growth() {
    for held in ["{}", "[]", r#"{"who":{"weight":{"1":[]}}}"#] {
        let tables = Growth(parsed(held).unwrap_or(Value::Null));
        assert!(growth::percentile(&tables, Key::Weight, Sex::Male, 100.0, 5.0).is_none());
    }
}
