//! The number functions against the table Python wrote (`python3 tools/pycompat_data.py number_text`): a float's bits
//! as 16 hex digits, then what Python's `format()` and `round()` make of it. And `parse_float` against `float_text`: a
//! string, then what `float()` makes of it.

use proptest::prelude::*;
use pycompat::number::{format_fixed, format_g, parse_float, round_to};

const TABLE: &str = include_str!("data/number_text.tsv");
const ROWS: usize = 5000;
const TEXTS: &str = include_str!("data/float_text.tsv");
const TEXT_ROWS: usize = 300;

/// The formats' columns, after the bits: (column, digits of `g` or places of `f`)
const G: [(usize, u8); 8] = [
    (1, 6),
    (2, 6),
    (4, 0),
    (5, 1),
    (6, 17),
    (8, 10),
    (9, 12),
    (10, 15),
];
const FIXED: [(usize, u8); 2] = [(3, 2), (7, 0)];
/// round()'s columns: (column, places)
const ROUNDS: [(usize, i32); 7] = [
    (11, -2),
    (12, 0),
    (13, 1),
    (14, 2),
    (15, 6),
    (16, -1),
    (17, -308),
];
const CELLS: usize = 18;

/// A JSON string's text, or None if it isn't one
fn json_string(cell: &str) -> Option<String> {
    let mut chars = cell.strip_prefix('"')?.strip_suffix('"')?.chars();
    let mut units: Vec<u16> = Vec::new();
    while let Some(c) = chars.next() {
        let c = match c {
            '\\' => match chars.next()? {
                'b' => '\u{8}',
                'f' => '\u{c}',
                'n' => '\n',
                'r' => '\r',
                't' => '\t',
                'u' => {
                    let hex: String = chars.by_ref().take(4).collect();
                    units.push(u16::from_str_radix(&hex, 16).ok()?);
                    continue;
                }
                other @ ('"' | '\\' | '/') => other,
                _ => return None,
            },
            '"' => return None,
            other => other,
        };
        units.extend_from_slice(c.encode_utf16(&mut [0; 2]));
    }
    String::from_utf16(&units).ok()
}

/// Every line's value and cells, after checking that each one was read
fn rows() -> Vec<(f64, Vec<&'static str>)> {
    let rows: Vec<_> = TABLE
        .lines()
        .filter_map(|line| {
            let cells: Vec<&str> = line.split('\t').collect();
            let bits = u64::from_str_radix(cells.first()?, 16).ok()?;
            (cells.len() == CELLS).then(|| (f64::from_bits(bits), cells))
        })
        .collect();
    assert_eq!(rows.len(), TABLE.lines().count(), "a line isn't a row");
    assert_eq!(rows.len(), ROWS);
    rows
}

fn none_differ(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

fn text_differences(columns: &[(usize, u8)], format: fn(f64, u8) -> String) -> Vec<String> {
    let mut differ = Vec::new();
    for (number, (value, cells)) in rows().into_iter().enumerate() {
        for &(column, digits) in columns {
            let python = cells.get(column).and_then(|cell| json_string(cell));
            let rust = format(value, digits);
            if python.as_ref() != Some(&rust) {
                differ.push(format!(
                    "row {}, {value:e} at {digits}: Python {python:?}, Rust {rust:?}",
                    number + 1
                ));
            }
        }
    }
    differ
}

#[test]
fn g_matches_python() {
    none_differ(&text_differences(&G, format_g));
}

#[test]
fn fixed_matches_python() {
    none_differ(&text_differences(&FIXED, format_fixed));
}

/// `!` is where Python raises OverflowError: there the result is infinite, from a finite number
#[test]
fn round_matches_python() {
    let mut differ = Vec::new();
    let mut refused = 0;
    for (number, (value, cells)) in rows().into_iter().enumerate() {
        for (column, places) in ROUNDS {
            let python = cells.get(column).copied().unwrap_or_default();
            let rust = round_to(value, places);
            let same = if python == "!" {
                refused += 1;
                value.is_finite() && rust.is_infinite() && rust.signum() == value.signum()
            } else {
                u64::from_str_radix(python, 16).ok() == Some(rust.to_bits())
            };
            if !same {
                differ.push(format!(
                    "row {}, round({value:e}, {places}): Python {python}, Rust {:016x}",
                    number + 1,
                    rust.to_bits()
                ));
            }
        }
    }
    none_differ(&differ);
    assert!(refused > 0, "no row Python refuses");
}

#[test]
fn zero_keeps_its_sign_and_a_tie_goes_to_even() {
    assert_eq!(format_fixed(-0.0, 2), "-0.00");
    assert_eq!(format_fixed(0.125, 2), "0.12");
}

/// Past the places a float has, `round()` gives the number back, and below the largest, zero with its sign
#[test]
fn round_at_the_ends_of_places() {
    let bits = |x: f64, places| round_to(x, places).to_bits();
    for places in [324, i32::MAX] {
        assert_eq!(bits(-1.5, places), (-1.5_f64).to_bits());
        assert_eq!(bits(5e-324, places), 5e-324_f64.to_bits());
    }
    for places in [-309, i32::MIN] {
        assert_eq!(bits(-f64::MAX, places), (-0.0_f64).to_bits());
        assert_eq!(bits(1.5, places), 0.0_f64.to_bits());
    }
    // Python: 0.0
    assert_eq!(bits(5e-324, 323), 0.0_f64.to_bits());
}

#[test]
fn float_of_text_matches_python() {
    let mut differ = Vec::new();
    let mut read = 0;
    for (number, line) in TEXTS.lines().enumerate() {
        let Some((text, python)) = line.split_once('\t') else {
            continue;
        };
        let Some(text) = json_string(text) else {
            continue;
        };
        read += 1;
        let rust = parse_float(&text).map_or("!".to_owned(), |x| format!("{:016x}", x.to_bits()));
        if rust != python {
            differ.push(format!(
                "row {}, {text:?}: Python {python}, Rust {rust}",
                number + 1
            ));
        }
    }
    assert_eq!(read, TEXT_ROWS);
    assert_eq!(TEXTS.lines().count(), TEXT_ROWS);
    none_differ(&differ);
}

/// 10,000 characters after stripping are read, one more is refused: Rust's own parse stops counting an exponent's
/// digits, so a far longer text could be read wrong
#[test]
fn a_number_text_over_10000_characters_is_refused() {
    let longest = format!("{}1", "0".repeat(9999));
    assert_eq!(parse_float(&longest), Some(1.0));
    assert_eq!(parse_float(&format!(" \u{3000}{longest}\n ")), Some(1.0));
    assert_eq!(parse_float(&format!("0{longest}")), None);
    // Python: 1.0
    let wrong_in_rust = format!("0.{}1e700001", "0".repeat(700_000));
    assert_eq!(parse_float(&wrong_in_rust), None);
}

proptest! {
    #[test]
    fn no_text_panics(text in any::<String>(), near in "[ \u{1c}\u{a0}0-9._eE+-]{0,24}") {
        for text in [text, near] {
            let _read: Option<f64> = parse_float(&text);
        }
    }

    #[test]
    fn no_number_panics(bits: u64, digits: u8, places: i32, near in -400_i32..400) {
        let x = f64::from_bits(bits);
        prop_assert!(!format_g(x, digits).is_empty());
        prop_assert!(!format_fixed(x, digits).is_empty());
        for places in [places, near] {
            let rounded = round_to(x, places);
            prop_assert_eq!(rounded.is_nan(), x.is_nan());
            prop_assert!(x.is_nan() || rounded.is_sign_negative() == x.is_sign_negative());
        }
    }
}
