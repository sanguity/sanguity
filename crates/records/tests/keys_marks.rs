//! The marks against the table the server's own code wrote (`python3 tools/pycompat_data.py keys_marks`).

mod keyed_table;

use keyed_table::{check, gave, list, read, text};
use pycompat::json::{Int, Value};
use records::keys::marks::*;
use records::keys::source::Field;
use vault::password::Pepper;

const TABLE: &str = include_str!("data/keys_marks.tsv");

/// The made-up pepper the table is made under: the bytes 0 to 31
fn pepper() -> Pepper {
    let mut bytes = [0; 32];
    bytes.iter_mut().zip(0..).for_each(|(byte, n)| *byte = n);
    Pepper::from_bytes(bytes)
}

fn texts(v: &Value) -> Option<Vec<&str>> {
    list(v)?.iter().map(text).collect()
}

#[test]
fn every_row_of_the_table_is_tested() {
    assert_eq!(TABLE.lines().count(), 969);
}

#[test]
fn edit_target_is_python_s() {
    let pepper = pepper();
    check(TABLE, "edit_target", 34, |args| {
        Some(gave(edit_target(&pepper, text(args.first()?)?)))
    });
}

#[test]
fn cost_mark_is_python_s() {
    let pepper = pepper();
    check(TABLE, "cost_mark", 34, |args| {
        Some(gave(cost_mark(&pepper, text(args.first()?)?)))
    });
}

#[test]
fn point_key_is_python_s() {
    check(TABLE, "point_key", 316, |args| {
        let key = point_key(args.first()?, args.get(1)?);
        Some(key.map_or(None, gave))
    });
}

#[test]
fn pair_hash_is_python_s() {
    let pepper = pepper();
    check(TABLE, "pair_hash", 58, |args| {
        let (a, b) = (text(args.first()?)?, text(args.get(1)?)?);
        Some(gave(pair_hash(&pepper, a, b)))
    });
}

#[test]
fn lab_map_is_python_s() {
    let pepper = pepper();
    check(TABLE, "lab_map", 150, |args| {
        let part = |at: usize| args.get(at).and_then(text);
        let pid = match args.get(4)? {
            Value::Null => None,
            Value::Int(Int::Small(n)) => Some(*n),
            _ => return None,
        };
        let (importer, name, unit, loinc) = (part(0)?, part(1)?, part(2)?, part(3)?);
        Some(gave(lab_map(&pepper, importer, name, unit, loinc, pid)))
    });
}

#[test]
fn unit_choice_is_python_s() {
    let pepper = pepper();
    check(TABLE, "unit_choice", 140, |args| {
        let code = match args.get(1)? {
            Value::Null => None,
            code => Some(text(code)?),
        };
        let (test, unit) = (text(args.first()?)?, text(args.get(2)?)?);
        Some(gave(unit_choice(&pepper, test, code, unit)))
    });
}

#[test]
fn csv_map_is_python_s() {
    let pepper = pepper();
    check(TABLE, "csv_map", 51, |args| {
        Some(gave(csv_map(&pepper, &texts(args.first()?)?)))
    });
}

#[test]
fn look_is_python_s() {
    let pepper = pepper();
    check(TABLE, "look", 70, |args| {
        let parts: Vec<Field> = list(args.get(1)?)?
            .iter()
            .map(|v| match v {
                Value::Null => Field::Null,
                Value::Str(s) => Field::Text(s),
                other => Field::Json(other),
            })
            .collect();
        Some(gave(look(&pepper, text(args.first()?)?, &parts)))
    });
}

#[test]
fn shown_is_python_s() {
    check(TABLE, "shown", 9, |args| {
        Some(gave(shown(list(args.first()?)?)))
    });
}

#[test]
fn rows_held_is_python_s() {
    check(TABLE, "rows_held", 107, |args| {
        let held = rows_held(args.first()?).into_iter().map(Value::Str);
        Some(Some(Value::Array(held.collect())))
    });
}

#[test]
fn pair_order_does_not_matter() {
    let pepper = pepper();
    let pairs = [
        ("a", "b"),
        ("a", "a\u{1e}"),
        ("\u{e000}", "\u{10000}"),
        ("", "x"),
    ];
    for (a, b) in pairs {
        assert_eq!(pair_hash(&pepper, a, b), pair_hash(&pepper, b, a));
        assert_eq!(pair_hash(&pepper, a, b).len(), 32);
    }
}

#[test]
fn a_whole_number_and_a_float_differ_where_python_differs() {
    let key = |point: &str| {
        let series = read(r#"{"name": "Made Up", "unit": "mg/dL"}"#)?;
        point_key(&series, &read(point)?).ok()
    };
    let whole = key(r#"["2026-01-02", 5]"#);
    assert_eq!(
        whole.as_deref(),
        Some("pt\u{1f}n:made up\u{1f}mg/dl\u{1f}2026-01-02\u{1f}5")
    );
    assert_eq!(
        key(r#"["2026-01-02", 5.0]"#).as_deref(),
        Some("pt\u{1f}n:made up\u{1f}mg/dl\u{1f}2026-01-02\u{1f}5.0")
    );
    // the value as reported is what counts, where there is one
    assert_eq!(key(r#"["2026-01-02", 5.0, 0, 9, "", "5"]"#), whole);
}
