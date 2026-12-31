//! What keys are made of from a test's name and unit: against what Python wrote (`python3 tools/pycompat_data.py
//! keys_names`), a few cases by hand, and any text at all.

use proptest::prelude::*;
use records::keys::names::{
    even_header, name_norm, test_of, unit_for, unit_ident, unit_key, unit_norm, unit_plain,
    unit_split,
};

const TABLE: &str = include_str!("data/keys_names.tsv");

/// The text a JSON string stands for, as Python writes it in ASCII; None if it isn't one
fn unquoted(json: &str) -> Option<String> {
    let inner = json.strip_prefix('"')?.strip_suffix('"')?;
    let mut units = Vec::new(); // UTF-16, as \u escapes are
    let mut chars = inner.chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            units.extend_from_slice(c.encode_utf16(&mut [0; 2]));
            continue;
        }
        units.push(match chars.next()? {
            'b' => 8,
            't' => 9,
            'n' => 10,
            'f' => 12,
            'r' => 13,
            'u' => {
                let hex: String = chars.by_ref().take(4).collect();
                u16::from_str_radix(&hex, 16).ok()?
            }
            c @ ('"' | '\\') => u16::try_from(c).ok()?,
            _ => return None,
        });
    }
    String::from_utf16(&units).ok()
}

/// The fields after the first of every line that starts `"kind"`
fn rows(kind: &str) -> Vec<Vec<&'static str>> {
    let tag = format!("\"{kind}\"");
    TABLE
        .lines()
        .map(|line| line.split('\t').collect::<Vec<_>>())
        .filter(|fields| fields.first() == Some(&tag.as_str()))
        .map(|fields| fields.into_iter().skip(1).collect())
        .collect()
}

fn check(differ: Vec<String>) {
    let first: Vec<&String> = differ.iter().take(10).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

#[test]
fn every_line_is_of_a_kind() {
    let counted = rows("s").len() + rows("f").len() + rows("t").len();
    assert_eq!(counted, TABLE.lines().count());
    assert!(rows("s").len() > 8000);
    assert_eq!(rows("f").len(), 198); // 11 tests by 18 units
    assert_eq!(rows("t").len(), 7);
}

#[test]
fn names_match_python() {
    type Function = fn(&str) -> String;
    let functions: [(&str, Function); 7] = [
        ("name_norm", name_norm),
        ("unit_ident", unit_ident),
        ("unit_norm", unit_norm),
        ("unit_key", unit_key),
        ("unit_split", unit_split),
        ("even_header", even_header),
        ("unit_plain", unit_plain),
    ];
    let mut differ = Vec::new();
    for row in rows("s") {
        let fields: Vec<String> = row.iter().map(|f| unquoted(f).unwrap()).collect();
        let [s, python @ ..] = fields.as_slice() else {
            panic!("an empty row");
        };
        assert_eq!(python.len(), functions.len(), "{s:?}");
        for ((name, function), python) in functions.iter().zip(python) {
            let rust = function(s);
            if &rust != python {
                differ.push(format!("{name}({s:?}): Python {python:?}, Rust {rust:?}"));
            }
        }
    }
    check(differ);
}

#[test]
fn unit_for_matches_python() {
    let mut differ = Vec::new();
    for row in rows("f") {
        let fields: Vec<String> = row.iter().map(|f| unquoted(f).unwrap()).collect();
        let [canon, u, python] = fields.as_slice() else {
            panic!("not three fields");
        };
        let rust = unit_for(canon, u);
        if &rust != python {
            differ.push(format!(
                "unit_for({canon:?}, {u:?}): Python {python:?}, Rust {rust:?}"
            ));
        }
    }
    check(differ);
}

#[test]
fn test_of_matches_python() {
    let mut differ = Vec::new();
    for row in rows("t") {
        let [asked, name, python] = row.as_slice() else {
            panic!("not three fields");
        };
        let asked = (*asked != "null").then(|| unquoted(asked).unwrap());
        let (name, python) = (unquoted(name).unwrap(), unquoted(python).unwrap());
        let rust = test_of(asked.as_deref(), &name);
        if rust != python {
            differ.push(format!(
                "test_of({asked:?}, {name:?}): Python {python:?}, Rust {rust:?}"
            ));
        }
    }
    check(differ);
}

#[test]
fn a_subscript_is_part_of_a_name_but_a_header_spells_it_out() {
    assert_eq!(
        name_norm("\u{3b2}\u{2082}-microglobulin"),
        "\u{3b2}\u{2082} microglobulin"
    );
    assert_eq!(
        even_header("\u{3b2}\u{2082}-microglobulin"),
        "\u{3b2}2 microglobulin"
    );
}

#[test]
fn micro_signs_differ() {
    // the Greek mu is left as it is by what's kept in a hash, the micro sign is a u
    assert_eq!(unit_ident("10\u{b3}/\u{3bc}L"), "10\u{b3}/\u{3bc}l");
    assert_eq!(unit_ident("10\u{b3}/\u{b5}L"), "10\u{b3}/ul");
    // where units are only compared, both are a u
    for u in ["10\u{b3}/\u{3bc}L", "10\u{b3}/\u{b5}L"] {
        assert_eq!(unit_norm(u), "k/ul");
        assert_eq!(unit_key(u), "k/ul");
        assert_eq!(unit_split(u), "k/ul");
    }
}

#[test]
fn per_cubic_millimetre_joins_only_where_it_may() {
    assert_eq!(unit_norm("Tho/cmm"), "k/ul");
    assert_eq!(unit_key("x10E3/mm3"), "k/ul");
    // frozen: a series an importer split stays split
    assert_eq!(unit_split("Tho/cmm"), "tho/cmm");
    assert_eq!(unit_split("K/cumm"), "k/cumm");
    assert_eq!(unit_ident("10*3/cmm"), "10*3/cmm");
}

#[test]
fn a_monovalent_ion_and_mchc_have_rules_of_their_own() {
    assert_eq!(unit_for("Sodium, Blood", "mEq/L"), "mmol/l");
    assert_eq!(unit_for("Calcium", "mEq/L"), "meq/l");
    assert_eq!(unit_for("MCHC", "%"), "g/dl");
    assert_eq!(unit_for("Hemoglobin", "Seconds"), "sec");
    assert_eq!(test_of(Some("Sodium"), "Sodium (mg/dL)"), "Sodium");
    assert_eq!(test_of(None, "Sodium"), "Sodium");
}

/// As in Python: folding a sharp s leaves an s that the accent after it composes with only the next time
#[test]
fn a_header_evened_again_can_compose_what_folding_took_apart() {
    let once = even_header("\u{df}\u{301}");
    assert_eq!(once, "ss\u{301}");
    assert_eq!(even_header(&once), "s\u{15b}");
}

#[test]
fn a_csv_series_unit_is_only_evened_in_writing() {
    assert_eq!(unit_plain(" X10E3 / \u{3bc}L "), "x10e3/ul");
    assert_eq!(unit_plain("10\u{b3}/\u{b5}L"), "10\u{b3}/ul");
    assert_eq!(unit_plain("Tho/cmm"), "tho/cmm");
    assert_eq!(unit_key("X10E3 / \u{3bc}L"), "k/ul");
}

/// Any text, with the pieces the units' rules look for often in it
fn any_text() -> impl Strategy<Value = String> {
    prop_oneof![
        any::<String>(),
        "(x|10|\\*|\\^|e|3|6|\u{b3}|\u{2076}|/|tho|u|s|and|mil|c|\\.|mm|\\[hg\\]| |\u{b5}|\u{130}|\u{3a3}|\u{378}){0,24}",
    ]
}

proptest! {
    #[test]
    fn no_panic(s in any_text(), canon in any_text()) {
        for function in [
            name_norm, unit_ident, unit_norm, unit_key, unit_split, even_header, unit_plain,
        ] {
            function(&s);
        }
        unit_for(&canon, &s);
        test_of(Some(&canon), &s);
    }

    /// A name remembered again is the same name. A header evened out again need not be (below), but then stays.
    #[test]
    fn a_name_evened_twice_is_evened_once(s in any_text()) {
        let name = name_norm(&s);
        prop_assert_eq!(name_norm(&name), name);
        let twice = even_header(&even_header(&s));
        prop_assert_eq!(even_header(&twice), twice);
    }
}
