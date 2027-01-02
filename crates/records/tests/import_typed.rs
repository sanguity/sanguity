//! Records typed by hand, held to what 0.4.2 reads of the same (`python3 tools/pycompat_data.py typed_rows`)

use pycompat::date::Date;
use pycompat::json::{self, Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::import::Data;
use records::import::typed::{
    Built, Row, TooMany, check_limits, combine, event_base, lab_rows, problems, read_rows,
};
use records::import::typed::{KINDS, KindOf, Origin, Record, Seen, Stored, build, read_items};
use records::import::typed::{own_payment_keys, watch_duplicates, watch_replaces};
use records::labs::names::LabNames;
use std::convert::Infallible;

/// How what is sent is read
type Reading = fn(&Value) -> Value;

const TABLE: &str = include_str!("data/typed_rows.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

const GONE: &str = "has a file that isn't uploaded any more: choose it again";

/// What the tests share; in a module of its own, where a helper may fail by panicking
#[cfg(test)]
mod help {
    use super::*;

    pub(super) fn value(text: &str) -> Value {
        let options = Options {
            max_depth: 100,
            keep_decimals: false,
        };
        json::read(text, &options).expect("the table's JSON").value // weakened: a wrong table or reading fails the test here
    }

    pub(super) fn part<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
        match v {
            Value::Object(map) => map.get(key),
            _ => None,
        }
    }

    pub(super) fn list<'a>(v: &'a Value, key: &str) -> &'a [Value] {
        match part(v, key) {
            Some(Value::Array(items)) => items,
            _ => &[],
        }
    }

    pub(super) fn said<'a>(v: &'a Value, key: &str) -> Option<&'a str> {
        match part(v, key) {
            Some(Value::Str(s)) => Some(s),
            _ => None,
        }
    }

    pub(super) fn text(s: &str) -> Value {
        Value::Str(s.to_owned())
    }

    pub(super) fn number(n: usize) -> Value {
        Value::Int(Int::Small(i64::try_from(n).expect("a small count"))) // weakened: a wrong table or reading fails the test here
    }

    pub(super) fn object<const N: usize>(entries: [(&'static str, Value); N]) -> Value {
        Value::Object(Object::from(entries))
    }

    pub(super) fn item<const N: usize>(entries: [(&'static str, &str); N]) -> Value {
        object(entries.map(|(k, v)| (k, text(v))))
    }

    pub(super) fn day(said: &str) -> Date {
        Date::parse(said).expect("a day") // weakened: a wrong table or reading fails the test here
    }

    /// The uploads the table's maker has
    pub(super) fn uploads(upload: i64, name: &str) -> Result<Stored, String> {
        let (file, ext) = match (upload, name) {
            (7, "scan.pdf") => ("7/a", "pdf"),
            (7, "x-ray.PNG") => ("7/b", "png"),
            (7, "photo.jpeg") => ("7/c", "jpg"),
            (7, "bad.pdf") => return Err("has a file that was refused: it isn't a PDF".to_owned()),
            (8, "scan.pdf") => ("8/a", "pdf"),
            _ => return Err(GONE.to_owned()),
        };
        Ok(Stored {
            file: file.to_owned(),
            ext: ext.to_owned(),
        })
    }

    /// The uploads, none of whose lookups fails
    pub(super) fn found(upload: i64, name: &str) -> Result<Result<Stored, String>, Infallible> {
        Ok(uploads(upload, name))
    }

    /// The items read on the day `today`
    pub(super) fn items_on(items: &[Value], today: &str) -> Vec<Record> {
        let Ok(records) = read_items(items, day(today), &mut found);
        records
    }

    /// The items read on the table's day
    pub(super) fn typed_in(items: &[Value]) -> Vec<Record> {
        items_on(items, "2027-01-02")
    }

    pub(super) fn filed(files: &[(String, String)]) -> Value {
        let mut held = Object::new();
        for (url, stored) in files {
            held.insert(url.clone(), text(stored));
        }
        Value::Object(held)
    }

    pub(super) fn places(origin: &Origin) -> Value {
        let three = |a: Value, b: usize, c: usize| Value::Array(vec![a, number(b), number(c)]);
        let events = origin.events.iter().map(|(id, n)| {
            let id = Value::Int(Int::Small(*id));
            Value::Array(vec![id, number(*n)])
        });
        let watch = origin.watch.iter().map(|(n, seen)| {
            let part = match seen {
                Seen::Day { metric, day, value } => {
                    vec![text("m"), text(metric), text(day), value.clone()]
                }
                Seen::Workout { key, start } => vec![text("w"), text(key), text(start)],
                Seen::Reading { list, at, values } => vec![
                    text("r"),
                    text(list),
                    text(at),
                    Value::Array(values.clone()),
                ],
            };
            Value::Array(vec![number(*n), Value::Array(part)])
        });
        let points = origin
            .points
            .iter()
            .map(|(name, i, n)| three(text(name), *i, *n));
        let meta = origin
            .meta
            .iter()
            .map(|(path, i, n)| three(text(path), *i, *n));
        let heights = origin
            .heights
            .iter()
            .map(|(n, h)| Value::Array(vec![number(*n), h.clone()]));
        object([
            ("events", Value::Array(events.collect())),
            ("points", Value::Array(points.collect())),
            ("meta", Value::Array(meta.collect())),
            ("watch", Value::Array(watch.collect())),
            ("heights", Value::Array(heights.collect())),
        ])
    }

    /// What items read as, and what those that read make
    pub(super) fn records(sent: &Value) -> Value {
        let today = said(sent, "today").unwrap_or("2027-01-02");
        let records = items_on(list(sent, "items"), today);
        let (built, origin) = build(records.iter().filter(|r| r.ok()), 0);
        let held = object([
            ("data", built.data.clone()),
            ("watch", built.watch.clone().unwrap_or(Value::Null)),
            ("files", filed(&built.files)),
            ("heights", Value::Array(built.heights.clone())),
        ]);
        object([
            (
                "records",
                Value::Array(records.iter().map(Record::to_value).collect()),
            ),
            ("built", held),
            ("origin", places(&origin)),
        ])
    }

    /// A save read with the pieces, in the order `records::import::typed` gives them
    pub(super) struct Save {
        pub(super) names: LabNames,
        pub(super) rows: Vec<Row>,
        /// For each result of a good row, the place of its series among the lab rows'
        pub(super) series: Vec<(usize, usize)>,
        pub(super) records: Vec<Record>,
        pub(super) built: Built,
        pub(super) origin: Origin,
        pub(super) data: Value,
    }

    pub(super) fn composed(sent: &Value) -> Save {
        let today = said(sent, "today").unwrap_or("2027-01-02");
        let (rows, items) = (list(sent, "rows"), list(sent, "items"));
        check_limits(rows.len(), items.len()).expect("a save in bounds"); // weakened: a wrong table or reading fails the test here
        let plain = LabNames::built_in();
        let rows = read_rows(rows, &plain, day(today));
        let kept = list(sent, "kept").iter().filter_map(|name| match name {
            Value::Str(name) => Some(name.clone()),
            _ => None,
        });
        let names = plain.as_reported(kept.collect());
        let built = lab_rows(&rows, &names, Edition::Server).expect("rows that build"); // weakened: a wrong table or reading fails the test here
        let good = rows
            .iter()
            .filter(|row| row.good().is_some())
            .map(|row| row.n);
        let series = built
            .as_ref()
            .map_or_else(Vec::new, |lab| good.zip(lab.series_of()).collect());
        let lab = built.map_or(Value::Null, |lab| Data::Labs(lab).node().into_value());
        let mut records = items_on(items, today);
        let born = said(sent, "born").unwrap_or_default();
        for record in &mut records {
            let typed = record.height().and_then(|height| said(height, "date"));
            if typed.is_some_and(|date| date < born) {
                let why = format!("has a date before the birth date in About this person ({born})");
                record.refuse("date", why);
            }
        }
        let base = event_base(&lab);
        let (built, origin) = build(records.iter().filter(|r| r.ok()), base);
        let data = combine(&lab, &built.data);
        Save {
            names,
            rows,
            series,
            records,
            built,
            origin,
            data,
        }
    }

    pub(super) fn row(date: &str, value: &str) -> Value {
        object([
            ("date", text(date)),
            ("test", text("Glucose")),
            ("value", text(value)),
        ])
    }

    /// What a save's rows and items read as, as the maker writes it
    pub(super) fn saved(sent: &Value) -> Value {
        let save = composed(sent);
        let described = save.rows.iter();
        let described = described.map(|r| r.describe(&save.names, None, false, None));
        let series = save.series.iter();
        let series = series.map(|(n, at)| Value::Array(vec![number(*n), number(*at)]));
        let bad = problems(&save.rows, &save.records);
        object([
            ("rows", Value::Array(described.collect())),
            ("series", Value::Array(series.collect())),
            (
                "records",
                Value::Array(save.records.iter().map(Record::to_value).collect()),
            ),
            ("watch", save.built.watch.clone().unwrap_or(Value::Null)),
            ("files", filed(&save.built.files)),
            ("heights", Value::Array(save.built.heights.clone())),
            ("origin", places(&save.origin)),
            ("data", save.data.clone()),
            (
                "problems",
                Value::Array(bad.iter().map(|p| text(p)).collect()),
            ),
        ])
    }

    /// What the records typed are, beside a watch summary and payments a profile has
    pub(super) fn had(sent: &Value) -> Value {
        let records = typed_in(list(sent, "items"));
        let (mut built, origin) = build(records.iter().filter(|r| r.ok()), 0);
        let have = part(sent, "have").expect("a summary"); // weakened: a wrong table or reading fails the test here
        let tz = said(sent, "tz").map(|name| Zone::named(name).expect("a zone")); // weakened: a wrong table or reading fails the test here
        let duplicates = watch_duplicates(have, &origin.watch, tz.as_ref());
        let replaces = watch_replaces(have, &origin.watch, tz.as_ref());
        let replaces = replaces.into_iter().map(|(n, notes)| {
            let notes = notes.iter().map(|note| text(note)).collect();
            Value::Array(vec![number(n), Value::Array(notes)])
        });
        let keys = list(sent, "keys").iter().filter_map(|k| match k {
            Value::Str(k) => Some(k.clone()),
            _ => None,
        });
        own_payment_keys(&mut built.data, keys);
        let paid = part(&built.data, "outOfPocket");
        let payments = paid.map_or(&[][..], |paid| list(paid, "payments"));
        object([
            (
                "duplicates",
                Value::Array(duplicates.into_iter().map(number).collect()),
            ),
            ("replaces", Value::Array(replaces.collect())),
            ("payments", Value::Array(payments.to_vec())),
        ])
    }

    /// The two texts around the first character that differs
    pub(super) fn differs(got: &str, expected: &str) -> (String, String) {
        let same = got
            .chars()
            .zip(expected.chars())
            .take_while(|(a, b)| a == b)
            .count();
        let around = |s: &str| {
            s.chars()
                .skip(same.saturating_sub(80))
                .take(200)
                .collect::<String>()
        };
        (around(got), around(expected))
    }
}

#[cfg(test)]
use help::*;

#[test]
fn typed_rows_match_python() {
    let mut wrong = Vec::new();
    for line in TABLE.lines() {
        let mut parts = line.split('\t');
        let (Some(name), Some(sent), Some(expected)) = (parts.next(), parts.next(), parts.next())
        else {
            panic!("a row of three");
        };
        let sent = value(sent);
        // what is sent, by what it holds beside the items
        let others: &[(&str, Reading)] = &[("have", had), ("rows", saved)];
        let other = others.iter().find(|(key, _)| part(&sent, key).is_some());
        let read_as = other.map_or(records as Reading, |(_, read_as)| *read_as);
        let got = json::write(&read_as(&sent), PYTHON);
        if got != expected {
            wrong.push((name, differs(&got, expected)));
        }
    }
    assert!(
        wrong.is_empty(),
        "{} rows differ: {:#?}",
        wrong.len(),
        &wrong[..wrong.len().min(8)]
    );
}

#[test]
fn a_save_holds_200_rows_and_100_records() {
    assert_eq!(check_limits(200, 100), Ok(()));
    let said = |over: Result<(), TooMany>| over.err().map(|over| over.to_string());
    assert_eq!(
        said(check_limits(201, 0)).as_deref(),
        Some("List should have at most 200 items after validation, not 201")
    );
    assert_eq!(
        said(check_limits(0, 101)).as_deref(),
        Some("List should have at most 100 items after validation, not 101")
    );
}

#[test]
fn the_lab_rows_are_read_before_any_name_is_kept_as_typed() {
    let potassium = object([
        ("date", text("2026-03-04")),
        ("test", text("Potassium, Blood")),
        ("value", text("5.9 mEq/L")),
        ("unit", text("mmol/L")),
    ]);
    let sent = object([
        ("rows", Value::Array(vec![potassium.clone()])),
        ("kept", Value::Array(vec![text("Potassium, Blood")])),
    ]);
    let save = composed(&sent);
    let line = save.rows[0].describe(&save.names, None, false, None);
    assert_eq!(part(&line, "value"), Some(&Value::Float(5.9)));
    // read with the name kept as typed, the unit after the number is no longer known as the test's
    let read = read_rows(&[potassium], &save.names, day("2027-01-02"));
    let line = read[0].describe(&save.names, None, false, None);
    assert_eq!(part(&line, "value"), Some(&Value::Null));
}

#[test]
fn records_are_numbered_after_the_highest_lab_event() {
    assert_eq!(
        event_base(&value(r#"{"events": [{"id": 5}, {"id": 2}]}"#)),
        5
    );
    assert_eq!(event_base(&value(r#"{"events": []}"#)), 0);
    assert_eq!(event_base(&Value::Null), 0);
    let Ok(none) = lab_rows(&[], &LabNames::built_in(), Edition::Server) else {
        panic!("no rows build nothing");
    };
    assert!(none.is_none());
}

#[test]
fn a_record_gives_its_height_and_its_files() {
    let got = typed_in(&[
        item([
            ("kind", "height"),
            ("date", "2026-03-04"),
            ("height", "170"),
        ]),
        item([
            ("kind", "document"),
            ("date", "2026-03-04"),
            ("title", "t"),
            ("upload", "7"),
            ("file", "scan.pdf"),
        ]),
    ]);
    let height = got[0].height().and_then(|h| said(h, "date"));
    assert_eq!(height, Some("2026-03-04"));
    assert!(got[0].files().is_empty() && got[1].height().is_none());
    assert_eq!(
        got[1].files(),
        [("7/scan.pdf".to_owned(), "7/a".to_owned())]
    );
}

#[test]
fn a_record_refused_adds_nothing() {
    let mut got = typed_in(&[item([
        ("kind", "height"),
        ("date", "2026-03-04"),
        ("height", "170"),
    ])]);
    got[0].refuse("date", "is made up");
    got[0].refuse("date", "is made up");
    got[0].refuse("date", "is still made up");
    assert!(!got[0].ok() && got[0].parts.is_none());
    assert_eq!(got[0].problems, ["is made up", "is still made up"]);
    assert_eq!(got[0].fields, [("date", "is made up".to_owned())]);
    assert_eq!(
        problems(&[], &got),
        ["Record 1 (height) is made up; is still made up."]
    );
}

#[test]
fn a_lookup_that_fails_ends_the_reading() {
    let document = |name| {
        item([
            ("kind", "document"),
            ("date", "2026-03-04"),
            ("title", name),
            ("upload", "7"),
            ("file", "scan.pdf"),
        ])
    };
    let mut asked = 0;
    let mut broken = |_: i64, _: &str| -> Result<Result<Stored, String>, &'static str> {
        asked += 1;
        Err("broken")
    };
    let got = read_items(
        &[document("a"), document("b")],
        day("2027-01-02"),
        &mut broken,
    );
    assert_eq!(got.err(), Some("broken"));
    assert_eq!(asked, 1);
}

#[test]
fn the_records_data_is_put_after_the_lab_rows() {
    let lab = value(r#"{"events": [{"id": 1}], "details": {"1": {}}, "labs": [1], "costs": []}"#);
    let items = value(
        r#"{"events": [{"id": 2}], "details": {"2": {}}, "labs": [2], "costs": [3], "problems": [4]}"#,
    );
    assert_eq!(
        json::write(&combine(&lab, &items), PYTHON),
        r#"{"events": [{"id": 1}, {"id": 2}], "labs": [1, 2], "costs": [3], "details": {"1": {}, "2": {}}, "problems": [4]}"#
    );
}

#[test]
fn a_row_says_what_the_profile_has_of_it() {
    let sent = object([("rows", Value::Array(vec![row("2026-03-04", "5.5")]))]);
    let save = composed(&sent);
    let said_of = |matched| save.rows[0].describe(&save.names, matched, true, Some("range"));
    let line = said_of(Some("Sugar, made up"));
    assert_eq!(said(&line, "name"), Some("Sugar, made up"));
    assert_eq!(said(&line, "copy"), Some("range"));
    assert_eq!(part(&line, "duplicate"), Some(&Value::Bool(true)));
    assert_eq!(
        said(&said_of(Some("")), "name"),
        said(&said_of(None), "name")
    );
}

#[test]
fn nothing_typed_is_said_in_debug() {
    let sent = object([
        ("rows", Value::Array(vec![row("2026-03-04", "5.5")])),
        (
            "items",
            Value::Array(vec![item([
                ("kind", "problem"),
                ("name", "Private matter"),
            ])]),
        ),
    ]);
    let save = composed(&sent);
    let said = format!("{:?} {:?}", save.rows, save.records);
    assert!(!said.contains("Private") && !said.contains("5.5"), "{said}");
}

#[test]
fn a_day_typed_as_words() {
    for date in ["3 Apr 2026", "Apr 3, 2026", "April 3 2026"] {
        let got = typed_in(&[item([("kind", "visit"), ("date", date)])]);
        let record = &got[0];
        assert!(record.ok(), "{:?}", record.problems);
        let parts = record.summary_parts.as_ref().expect("a summary"); // weakened: a wrong table or reading fails the test here
        assert_eq!(parts[1], "2026-04-03");
    }
}

#[test]
fn glucose_in_mmol() {
    let typed = item([
        ("kind", "home_glucose"),
        ("date", "2026-09-01"),
        ("glucose", "5.5"),
        ("glucose_unit", "mmol/L"),
    ]);
    let records = typed_in(&[typed]);
    let (built, _) = build(&records, 0);
    let watch = built.watch.as_ref().expect("a reading"); // weakened: a wrong table or reading fails the test here
    assert_eq!(
        json::write(
            &Value::Array(list(watch, "glucose_readings").to_vec()),
            PYTHON
        ),
        r#"[["2026-09-01T12:00:00", 99.09, null, "Typed in", null]]"#
    );
}

#[test]
fn keys_are_python_s() {
    // SHA-256 of "visit\x1f2026-05-04t07:30:00\x1fcheck-up\x1fmade-up clinic\x1fdr. a", its first 16 hex
    let visit = item([
        ("kind", "visit"),
        ("date", "2026-05-04"),
        ("time", "07:30"),
        ("title", "Check-up"),
        ("where", "Made-up  Clinic"),
        ("who", "Dr. A"),
    ]);
    let (built, _) = build(&typed_in(&[visit]), 0);
    let events = list(&built.data, "events");
    assert_eq!(said(&events[0], "key"), Some("manual:h:31e8aeebd1017fd6"));
}

#[test]
fn a_record_typed_twice_adds_nothing_the_second_time() {
    let visit = item([("kind", "visit"), ("date", "2026-03-04")]);
    let got = typed_in(&[visit.clone(), visit]);
    let second = &got[1];
    assert!(!second.ok() && second.parts.is_none());
    assert_eq!(second.problems, ["repeats record 1"]);
    let (built, _) = build(got.iter().filter(|r| r.ok()), 0);
    assert_eq!(list(&built.data, "events").len(), 1);
}

#[test]
fn the_kinds_and_their_names() {
    assert_eq!(KINDS.len(), 21);
    for kind in KINDS {
        assert_eq!(KindOf::named(kind.name()), Some(kind));
        assert!(!kind.fields().is_empty());
    }
    assert_eq!(KindOf::named("boat"), None);
}
