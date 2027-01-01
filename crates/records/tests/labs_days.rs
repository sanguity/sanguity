//! Days and times as files write them, held to what 0.4.2 reads of the same texts.

use pycompat::date::DateTime;
use pycompat::json::{self, Options, Style, Value};
use records::labs::days::{instant, iso, real, says_a_date, ymd};

const TABLE: &str = include_str!("data/days.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

/// What a function that notes gives, as the table writes it: [the text or null, what was noted]
fn noting(f: fn(&str, Option<&mut Vec<String>>) -> Option<String>, s: &str) -> Value {
    let mut seen = Vec::new();
    let got = f(s, Some(&mut seen)).map_or(Value::Null, Value::Str);
    Value::Array(vec![
        got,
        Value::Array(seen.into_iter().map(Value::Str).collect()),
    ])
}

#[test]
fn days_match_python() {
    let mut counts = [0usize; 5];
    let mut differ = Vec::new();
    for (at, line) in TABLE.lines().enumerate() {
        let mut columns = line.split('\t');
        let (name, args, gave) = (
            columns.next().unwrap(),
            read(columns.next().unwrap()),
            columns.next().unwrap(),
        );
        let Value::Array(args) = args else {
            panic!("line {at}")
        };
        let Some(Value::Str(s)) = args.first() else {
            panic!("line {at}")
        };
        let (kind, got) = match name {
            "real" => (0, noting(real, s)),
            "iso" => (1, noting(iso, s)),
            "ymd" => (2, noting(ymd, s)),
            "says_a_date" => (3, Value::Bool(says_a_date(s))),
            "instant" => (
                4,
                instant(s).map_or(Value::Null, |t| Value::Str(t.isoformat())),
            ),
            _ => panic!("line {at}"),
        };
        counts[kind] += 1;
        if json::write(&got, PYTHON) != gave {
            differ.push(at + 1);
        }
    }
    assert!(
        differ.is_empty(),
        "{} lines differ, first {:?}",
        differ.len(),
        differ.first()
    );
    assert!(counts.iter().all(|n| *n == counts[0] && *n > 3000));
}

#[test]
fn a_day_off_the_calendar_is_none_and_noted_once() {
    let mut seen = Vec::new();
    assert_eq!(real("2026-02-30", Some(&mut seen)), None);
    assert_eq!(seen, ["2026-02-30"]);
    // looked at without noting
    assert_eq!(real("2026-02-30", None), None);
    assert_eq!(iso("2026-02-30", None), None);
    assert_eq!(ymd("20260230", None), None);
}

#[test]
fn days_by_value() {
    assert_eq!(
        iso("2026-03-01", None).as_deref(),
        Some("2026-03-01T12:00:00")
    );
    assert_eq!(ymd("20260301", None).as_deref(), Some("2026-03-01"));
    let leap = "2026-03-01T23:59:60";
    assert_eq!(real(leap, None).as_deref(), Some(leap));
    let mut seen = Vec::new();
    assert_eq!(
        real("\u{662}\u{660}\u{662}\u{666}-03-01", Some(&mut seen)),
        None
    );
    assert_eq!(seen.len(), 1);
    assert_eq!(real("unknown", None).as_deref(), Some("unknown"));
    assert!(says_a_date(" 20260230"));
    assert!(!says_a_date("March 2026"));
    assert!(instant("2026-03-01").is_none());
    assert!(instant("2026-03-01T08:30:00-05:00") == DateTime::parse("2026-03-01T13:30:00+00:00"));
}
