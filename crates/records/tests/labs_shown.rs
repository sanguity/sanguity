//! Lab names as they are shown, and how many results a lab day is said to hold: against the page's own vectors and
//! what 0.4.2 wrote (`python3 tools/pycompat_data.py shown`)

mod keyed_table;

use std::collections::BTreeSet;
use std::time::{Duration, Instant};

use keyed_table::{Said, check, gave, list, read, text};
use proptest::prelude::*;
use proptest::test_runner::{Config, TestRunner};
use pycompat::json::{Object, Value};
use records::labs::names::LabNames;
use records::labs::shown::{
    chosen, day_counted, days_counted, display, names, panel, renamed, sanguity, tidy,
};
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;

const TABLE: &str = include_str!("data/shown.tsv");
const VECTORS: &str = include_str!("../../../tests/fixtures/lab-name-tidy.json");

fn object(v: &Value) -> Option<&Object> {
    match v {
        Value::Object(o) => Some(o),
        _ => None,
    }
}

fn texts(v: &Value) -> Option<Vec<&str>> {
    list(v)?.iter().map(text).collect()
}

fn word(s: Option<String>) -> Value {
    s.map_or(Value::Null, Value::Str)
}

/// An object's entries as pairs, in their order
fn pairs<'a>(entries: impl IntoIterator<Item = (&'a str, Value)>) -> Value {
    let pair = |(k, v): (&str, Value)| Value::Array(vec![Value::Str(k.to_owned()), v]);
    Value::Array(entries.into_iter().map(pair).collect())
}

fn object_pairs(o: &Object) -> Value {
    pairs(o.iter().map(|(k, v)| (k.as_str(), v.clone())))
}

fn shown_names(series: &[&str], rows: &[&str], reserved: &[&str]) -> Vec<(String, String)> {
    names(series, rows, reserved, &LabNames::built_in())
        .into_iter()
        .collect()
}

fn pair(name: &str, shown: &str) -> (String, String) {
    (name.to_owned(), shown.to_owned())
}

#[test]
fn lab_name_tidy_json() {
    let list = LabNames::built_in();
    let vectors = read(VECTORS).unwrap();
    let vectors = object(&vectors).unwrap();
    let groups = object(vectors.get("panel_name").unwrap()).unwrap();
    let mut panels = 0;
    for group in groups.values() {
        for (name, said) in object(group).unwrap().iter() {
            assert_eq!(Some(panel(name).as_str()), text(said), "{}", name.as_str());
            panels += 1;
        }
    }
    assert!(panels > 60, "{panels}");
    let tidied = self::list(vectors.get("tidy").unwrap()).unwrap();
    assert!(tidied.len() > 100, "{}", tidied.len());
    for vector in tidied {
        let vector = object(vector).unwrap();
        let name = text(vector.get("name").unwrap()).unwrap();
        let said = tidy(name);
        assert_eq!(
            Some(said.as_str()),
            text(vector.get("tidy").unwrap()),
            "{name}"
        );
        assert_eq!(tidy(&said), said, "{name} tidied again");
        if let Some(shown) = vector.get("shown") {
            let beside = vector
                .get("beside")
                .map_or_else(Vec::new, |v| texts(v).unwrap());
            let mut series = vec![name];
            series.extend(beside);
            let all = names(&series, &[], &[], &list);
            let got = all.get(name).map_or(name, String::as_str);
            assert_eq!(Some(got), text(shown), "{name}");
        }
    }
}

#[test]
fn tidy_twice_is_tidy_once() {
    let piece = prop_oneof![
        "(?s).{0,6}",
        "(%|,|:| -| |  |\\(|\\)|UA|CSF|Auto|Absolute|Relative|percent|Neut|Blasts|W/O|IRON|Uric|x|1){0,3}",
    ];
    let mut runner = TestRunner::new(Config {
        cases: 20_000,
        failure_persistence: None,
        ..Config::default()
    });
    runner
        .run(&prop::collection::vec(piece, 0..8), |pieces| {
            let name = pieces.concat();
            let once = tidy(&name);
            prop_assert_eq!(tidy(&once), once);
            Ok(())
        })
        .unwrap();
}

#[test]
fn shown_matches_python() {
    let base = LabNames::built_in();
    assert_eq!(TABLE.lines().count(), 7643);
    check(TABLE, "one", 4038, |args| {
        let [name] = args else { return None };
        let name = text(name)?;
        Some(Some(Value::Array(vec![
            word(display(name, &base)),
            Value::Str(tidy(name)),
            Value::Str(panel(name)),
            word(sanguity(name, &base)),
        ])))
    });
    check(TABLE, "panel", 41, |args| {
        let [name] = args else { return None };
        Some(gave(panel(text(name)?)))
    });
    check(TABLE, "names", 900, |args| {
        let [series, rows, reserved] = args else {
            return None;
        };
        let got = names(&texts(series)?, &texts(rows)?, &texts(reserved)?, &base);
        Some(Some(pairs(
            got.iter().map(|(k, v)| (k.as_str(), Value::Str(v.clone()))),
        )))
    });
    check(TABLE, "chosen", 917, |args| {
        let [name, nicknames, shown] = args else {
            return None;
        };
        Some(gave(chosen(text(name)?, nicknames, shown)))
    });
    check(TABLE, "renamed", 917, |args| {
        let [name, nicknames, shown] = args else {
            return None;
        };
        let got = renamed(text(name)?, nicknames, shown, &base);
        Some(Some(Value::Bool(got)))
    });
}

fn day(args: &[Value]) -> Option<Said> {
    let [body, items] = args else { return None };
    let items: Vec<Option<&Value>> = list(items)?.iter().map(Some).collect();
    Some(Some(object_pairs(&day_counted(object(body)?, &items))))
}

fn days(args: &[Value]) -> Option<Said> {
    let [events, details, days] = args else {
        return None;
    };
    let mut unread = Unread::default();
    let mut events: Vec<Event> = list(events)?
        .iter()
        .map(|e| object(e).map(|e| Event::read(e.clone(), &mut unread)))
        .collect::<Option<_>>()?;
    let days: BTreeSet<String> = texts(days)?.into_iter().map(str::to_owned).collect();
    days_counted(&mut events, object(details)?, &days);
    let left = events.into_iter().map(|e| object_pairs(&e.write()));
    Some(Some(Value::Array(left.collect())))
}

#[test]
fn counted_days_match_python() {
    check(TABLE, "day", 580, day);
    check(TABLE, "days", 250, days);
}

#[test]
fn some_names_by_value() {
    let list = LabNames::built_in();
    assert_eq!(tidy("IRON AND TIBC"), "Iron and TIBC");
    assert_eq!(tidy("PROTEIN, UA"), "Protein (urine)");
    assert_eq!(tidy("DAT Auto Control"), "DAT Auto Control");
    assert_eq!(sanguity("DAT Auto Control", &list), None);
    let none = Value::Null;
    assert_eq!(chosen("Zorb", &none, &none), "Zorb");
    assert!(!renamed("Zorb", &none, &none, &list));
}

#[test]
fn two_series_never_look_like_one() {
    assert_eq!(
        shown_names(&["Platelet Count"], &[], &[]),
        [pair("Platelet Count", "Platelets")]
    );
    assert_eq!(shown_names(&["Platelet Count", "Platelets"], &[], &[]), []);
    assert_eq!(
        shown_names(&["Neutrophils%", "Neutrophils %"], &[], &[]),
        []
    );
    assert_eq!(
        shown_names(&["Blasts, Absolute", "Blasts Absolute"], &[], &[]),
        []
    );
    assert_eq!(shown_names(&["TEMPERATURE"], &[], &["Temperature"]), []);
    // a row is no test of its own
    assert_eq!(
        shown_names(&["Platelet Count"], &["PLATELETS"], &[]),
        [pair("Platelet Count", "Platelets")]
    );
}

#[test]
fn a_lab_of_any_list_in_a_second_unit_is_the_list_s() {
    let list = LabNames::read(r#"{"labs": {"Bands Absolute": {}}}"#).unwrap();
    assert_eq!(tidy("Bands Absolute (x)"), "Bands (absolute) (x)");
    assert_eq!(sanguity("Bands Absolute (x)", &list), None);
    assert_eq!(
        sanguity("Bands Absolute (x)", &LabNames::default()).as_deref(),
        Some("Bands (absolute) (x)")
    );
}

#[test]
fn a_name_with_nothing_before_its_bracket_has_no_lab() {
    let list = LabNames::read(r#"{"labs": {"": {"display": "Zorb"}}}"#).unwrap();
    assert_eq!(display(" (x)", &list), None);
}

/// Everything here that reads a name, on one: the shortest of three times
fn time_of(name: &str, list: &LabNames) -> Duration {
    let once = || {
        let start = Instant::now();
        display(name, list);
        tidy(name);
        panel(name);
        sanguity(name, list);
        names(&[name], &[name], &[name], list);
        let nicknames = Value::Str(name.to_owned());
        chosen(name, &nicknames, &nicknames);
        renamed(name, &nicknames, &Value::Null, list);
        start.elapsed()
    };
    once().min(once()).min(once())
}

#[test]
fn long_names_are_linear() {
    // a name four times as long may take eight times as long: one read again from every place takes sixteen. The
    // slack is for a busy machine and the shortest times.
    const SHORT: usize = 8 << 10;
    let list = LabNames::built_in();
    for piece in [
        " ", "(", ")", " (", "A", "AB-", "A/", "W/O ", "a", ", ", ": ", "BCD ",
    ] {
        for (start, end) in [("", ""), ("X", ")"), ("X (", "")] {
            let of = |n: usize| {
                let name = format!("{start}{}{end}", piece.repeat(n / piece.len()));
                time_of(&name, &list)
            };
            let (short, long) = (of(SHORT), of(SHORT * 4));
            let most = short * 8 + Duration::from_millis(100);
            assert!(long <= most, "{start:?} {piece:?}: {short:?} then {long:?}");
        }
    }
}
