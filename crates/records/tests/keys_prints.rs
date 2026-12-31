//! The prints and export ids against the table the server's own code wrote (`python3 tools/pycompat_data.py
//! keys_prints`).

mod keyed_table;

use keyed_table::{Said, check, gave, list, read, text};
use pycompat::json::{Int, Value, py_str};
use records::keys::prints::*;
use records::keys::source::Field;

const TABLE: &str = include_str!("data/keys_prints.tsv");

fn part(args: &[Value], at: usize) -> Option<&str> {
    args.get(at).and_then(text)
}

fn refused(said: Result<String, PrintError>) -> Said {
    said.map_or(None, gave)
}

/// The export of a row's profile: its number, and when it was made, as Python's `str()` writes each
fn export(args: &[Value]) -> Option<Export> {
    Some(Export::new(&py_str(args.first()?), &py_str(args.get(1)?)))
}

#[test]
fn every_row_of_the_table_is_tested() {
    assert_eq!(TABLE.lines().count(), 1034);
}

#[test]
fn family_entry_is_python_s() {
    check(TABLE, "family_entry", 181, |args| {
        Some(refused(family_entry(args.first()?)))
    });
}

#[test]
fn export_named_is_python_s() {
    check(TABLE, "export_named", 374, |args| {
        let kind = match part(args, 0)? {
            "record" => Named::Record,
            "appointment" => Named::Appointment,
            "problem" => Named::Problem,
            "relative" => Named::Relative,
            "series" => Named::Series,
            "ecg" => Named::Ecg,
            _ => return None,
        };
        Some(refused(export_named(kind, args.get(1)?)))
    });
}

#[test]
fn emergency_item_is_python_s() {
    check(TABLE, "emergency_item", 48, |args| {
        Some(gave(emergency_item(part(args, 0)?, part(args, 1)?)))
    });
}

#[test]
fn row_print_is_python_s() {
    check(TABLE, "row_print", 121, |args| {
        let loose: Vec<&str> = list(args.get(1)?)?.iter().filter_map(text).collect();
        Some(refused(row_print(args.first()?, &loose)))
    });
}

#[test]
fn rules_print_is_python_s() {
    check(TABLE, "rules_print", 57, |args| {
        Some(refused(rules_print(list(args.first()?)?)))
    });
}

#[test]
fn config_print_is_python_s() {
    check(TABLE, "config_print", 36, |args| {
        Some(gave(config_print(part(args, 0)?)))
    });
}

#[test]
fn cookie_suffix_is_python_s() {
    check(TABLE, "cookie_suffix", 37, |args| {
        Some(gave(cookie_suffix(part(args, 0)?)))
    });
}

#[test]
fn offsite_target_is_python_s() {
    check(TABLE, "offsite_target", 18, |args| {
        let (kind, endpoint) = (part(args, 0)?, part(args, 1)?);
        let (bucket, prefix) = (part(args, 2)?, part(args, 3)?);
        Some(gave(offsite_target(kind, endpoint, bucket, prefix)))
    });
}

#[test]
fn export_id_is_python_s() {
    check(TABLE, "export_ids", 78, |args| {
        let mut export = export(args)?;
        let mut ids = vec![Value::Str(export.patient().to_owned())];
        for asked in list(args.get(2)?)? {
            let (resource, key) = list(asked)?.split_first()?;
            let key: Vec<Field> = key
                .iter()
                .map(|v| match v {
                    Value::Null => Field::Null,
                    Value::Str(s) => Field::Text(s),
                    other => Field::Json(other),
                })
                .collect();
            ids.push(Value::Str(export.export_id(text(resource)?, &key)));
        }
        Some(Some(Value::Array(ids)))
    });
}

#[test]
fn export_party_is_python_s() {
    check(TABLE, "export_party", 78, |args| {
        let Value::Object(more) = args.get(4)? else {
            return None;
        };
        let id = export(args)?.export_party(part(args, 2)?, args.get(3)?, more);
        Some(Some(id.map_or(Value::Null, Value::Str)))
    });
}

#[test]
fn export_bundle_is_python_s() {
    check(TABLE, "export_bundle", 6, |args| {
        Some(gave(export(args)?.export_bundle(part(args, 2)?)))
    });
}

/// The lists `tests/test_milestones.py` holds the page's `rulesPrint` to the server's with
#[test]
fn rules_print_matches_the_page() {
    let rule = |said: String, regex: bool, name: String, minutes: i64| {
        let entries = [
            ("match", Value::Str(said)),
            ("regex", Value::Bool(regex)),
            ("name", Value::Str(name)),
            ("minutes", Value::Int(Int::Small(minutes))),
        ];
        Value::Object(
            entries
                .into_iter()
                .map(|(key, value)| (key.to_owned(), value))
                .collect(),
        )
    };
    let owned = str::to_owned;
    let mut lists = vec![
        Vec::new(),
        vec![rule(owned("physical therapy"), false, owned("PT"), 45)],
        vec![
            rule(
                owned("^(pt|ot) \\d+"),
                true,
                owned("Caf\u{e9} \u{201c}rehab\u{201d} \u{2713} \u{1f3ca}"),
                600,
            ),
            rule(owned("a\tb\"c\\d\u{1}\u{2028}"), false, "x".repeat(80), 1),
        ],
    ];
    lists.extend(
        [1, 20, 21, 22, 55, 56, 64, 119, 200]
            .map(|n| vec![rule("y".repeat(n), false, owned("Z"), 30)]),
    );
    for rules in lists {
        let said = rules_print(&rules).ok();
        let row = TABLE.lines().find_map(|line| {
            let mut columns = line.strip_prefix("rules_print\t")?.split('\t');
            let args = read(columns.next()?)?;
            let asked = list(&args)?.first().and_then(list)?;
            (asked == rules).then(|| read(columns.next()?))?
        });
        assert!(said.is_some());
        assert_eq!(row.as_ref().and_then(text), said.as_deref());
    }
}
