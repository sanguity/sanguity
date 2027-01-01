//! Decimals against the table Python wrote (`python3 tools/pycompat_data.py decimals`, which says what its lines
//! hold).

use std::collections::HashSet;

use pycompat::decimal::{Dec, Round};
use pycompat::float_repr;

const TABLE: &str = include_str!("data/decimals.tsv");
const ROWS: usize = 5000;

fn written(value: Option<Dec>) -> String {
    value.map_or_else(|| "!".to_owned(), |value| value.plain())
}

fn dec(text: &str) -> Result<Dec, String> {
    Dec::parse(text).ok_or_else(|| format!("{text} isn't read"))
}

fn said(row: &[&str]) -> Result<Vec<String>, String> {
    let result = match row {
        [kind @ ("add" | "sub" | "mul" | "div" | "cmp"), a, b, _] => {
            let (a, b) = (dec(a)?, dec(b)?);
            match *kind {
                "add" => written(a.add(&b)),
                "sub" => written(a.sub(&b)),
                "mul" => written(a.mul(&b)),
                "div" => written(a.div(&b)),
                _ => (a.cmp(&b) as i8).to_string(),
            }
        }
        ["plus", a, _] => written(dec(a)?.plus()),
        ["plain", a, _] => dec(a)?.plain(),
        ["float", a, _] => float_repr(dec(a)?.to_f64()),
        [kind @ ("even" | "up"), a, places, _] => {
            let round = if *kind == "up" {
                Round::HalfUp
            } else {
                Round::HalfEven
            };
            let places = places.parse().map_err(|_| "a count".to_owned())?;
            written(dec(a)?.quantize(places, round))
        }
        [kind @ ("repr" | "exact"), a, _] => {
            let x: f64 = a.parse().map_err(|_| "a float".to_owned())?;
            written(if *kind == "repr" {
                Dec::of_repr(x)
            } else {
                Dec::of_f64(x)
            })
        }
        ["pow10", n, _] => written(Dec::pow10(n.parse().map_err(|_| "a count".to_owned())?)),
        _ => return Err("a line of no known kind".to_owned()),
    };
    let mut said: Vec<String> = row.iter().map(|&field| field.to_owned()).collect();
    if let Some(last) = said.last_mut() {
        *last = result;
    }
    Ok(said)
}

#[test]
fn decimals_match_python() -> Result<(), String> {
    let mut differ = Vec::new();
    for (at, line) in TABLE.lines().enumerate() {
        let row: Vec<&str> = line.split('\t').collect();
        let said = said(&row).map_err(|why| format!("row {}: {why}", at + 1))?;
        if said != row {
            differ.push(format!("row {}: Python {line}, Rust {said:?}", at + 1));
        }
    }
    assert_eq!(TABLE.lines().count(), ROWS);
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
    Ok(())
}

#[test]
fn ten_over_a_molar_mass() -> Result<(), String> {
    let quotient = dec("10")?.div(&dec("180.156")?);
    assert_eq!(written(quotient), "0.05550744909966917560336597171");
    Ok(())
}

#[test]
fn equal_by_value() -> Result<(), String> {
    let mut seen = HashSet::new();
    for text in [
        "1", "1.0", "1.000", "10E-1", "+1", "0", "-0.00", "0E+5", "100", "1E+2", "-1",
    ] {
        seen.insert(dec(text)?);
    }
    assert_eq!(seen.len(), 4);
    assert!(dec("-0")? == dec("0")?);
    assert!(dec("-2")? < dec("-1.5")?);
    assert!(dec("1E+3")? > dec("999.999")?);
    // what has more than 28 digits is not what the context makes of it
    let long = dec("1.00000000000000000000000000001")?;
    assert!(long.plus() != Some(long.clone()));
    assert_eq!(format!("{long:?}"), "Dec");
    Ok(())
}

#[test]
fn only_numbers_are_read() {
    let long = "1".repeat(20_000);
    for text in [
        "",
        " ",
        "-",
        ".",
        "e5",
        "1e",
        "1e+",
        "1..2",
        "1.2.3",
        "--1",
        "1 ",
        " 1",
        "1_000",
        "1,5",
        "0x1",
        "NaN",
        "Infinity",
        "inf",
        "١",
        "1e1000000",
        "1e-1000000",
        "1e99999999999999999999",
        long.as_str(),
    ] {
        assert!(Dec::parse(text).is_none(), "{text:.20}");
    }
    for x in [f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
        assert!(Dec::of_repr(x).is_none() && Dec::of_f64(x).is_none());
    }
}

/// What is far apart or far out is answered at once
#[test]
fn the_ends_of_the_range() -> Result<(), String> {
    let (huge, tiny, one) = (dec("1E+999999")?, dec("1E-999999")?, dec("1")?);
    let same = format!("1{}", "0".repeat(999_999));
    assert!(written(huge.add(&tiny)).starts_with(&same));
    assert!(huge.sub(&tiny) == Some(huge.clone()));
    assert!(one.add(&dec("0E-999999")?) == Some(one.clone()));
    assert!(huge.mul(&dec("10")?).is_none());
    assert!(huge.div(&tiny).is_none());
    assert!(tiny.mul(&tiny).is_none());
    assert!(one.div(&dec("0")?).is_none());
    assert!(dec("0")?.div(&dec("0")?).is_none());
    assert!(dec("0E+999999")?.mul(&huge) == dec("0").ok());
    assert!(huge.quantize(2, Round::HalfUp).is_none());
    assert!(one.quantize(i32::MAX, Round::HalfUp).is_none());
    assert_eq!(written(one.quantize(i32::MIN, Round::HalfUp)), "0");
    assert!(Dec::pow10(i32::MAX).is_none() && Dec::pow10(i32::MIN).is_none());
    assert_eq!(huge.to_f64(), f64::INFINITY);
    assert_eq!(tiny.to_f64(), 0.0);
    Ok(())
}

#[test]
fn a_zero_has_a_sign() -> Result<(), String> {
    let (less, more) = (dec("-0")?, dec("0")?);
    assert_eq!(written(less.add(&less)), "-0");
    assert_eq!(written(less.add(&more)), "0");
    assert_eq!(written(more.sub(&more)), "0");
    assert_eq!(written(less.sub(&more)), "-0");
    assert_eq!(written(less.plus()), "0");
    Ok(())
}

/// A zero's places go down as far as the context's least number, 1E-1000026
#[test]
fn a_zero_has_no_more_places_than_that() -> Result<(), String> {
    let small = dec("0E-999999")?;
    assert_eq!(written(small.mul(&small)).len(), 1_000_028);
    Ok(())
}

/// A zero has as many places as it is given, so the limit on them is its own too
#[test]
fn places_are_limited_for_a_zero() -> Result<(), String> {
    let zero = dec("-0")?;
    assert_eq!(written(zero.quantize(2, Round::HalfUp)), "-0.00");
    assert_eq!(written(zero.quantize(10_000, Round::HalfUp)).len(), 10_003);
    assert!(zero.quantize(10_001, Round::HalfUp).is_none());
    assert!(dec("0")?.quantize(i32::MAX, Round::HalfEven).is_none());
    Ok(())
}
