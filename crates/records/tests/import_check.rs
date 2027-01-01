//! What a parse returns, held to what the app can load.

use pycompat::json::{Int, Object, Options, Value, read};
use records::Edition;
use records::import::{Broken, Budget, Data, IMPORTERS, Limits, Read, beyond, check, check_data};
use records::labs::build::build;
use records::labs::names::LabNames;
use records::labs::number::{Comparator, Number};
use records::labs::ranges::Edge;
use records::labs::row::LabResult;

/// A parse whose data is this JSON; None if it isn't JSON
fn parsed(json: &str) -> Option<Read> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Some(Read {
        data: Data::Value(read(json, &options).ok()?.value),
        ..Read::default()
    })
}

fn object(pairs: Vec<(&str, Value)>) -> Value {
    Value::Object(
        pairs
            .into_iter()
            .map(|(k, v)| (k.to_owned(), v))
            .collect::<Object>(),
    )
}

fn text(n: usize) -> Value {
    Value::Str("\u{fc}".repeat(n))
}

fn data(events: Vec<Value>, labs: Vec<Value>) -> Read {
    Read {
        data: Data::Value(object(vec![
            ("events", Value::Array(events)),
            ("labs", Value::Array(labs)),
        ])),
        ..Read::default()
    }
}

#[test]
fn what_keeps_to_the_limits_has_no_problem() {
    let read = parsed(
        r#"{"events": [{"key": "a", "title": "x"}, {"key": "b"}], "labs": [{"key": "a", "name": "n", "pts": [1.5]}]}"#,
    )
    .unwrap();
    assert_eq!(check(&read), []);
    assert_eq!(check(&Read::default()), []);
    let at = data(
        vec![object(vec![("title", text(4096))])],
        vec![object(vec![
            ("name", text(4096)),
            ("unit", text(4096)),
            ("note", text(1024 * 1024)),
        ])],
    );
    assert_eq!(check(&at), []);
}

#[test]
fn check_says_every_problem() {
    let long = data(
        vec![object(vec![("title", text(4097))])],
        vec![
            object(vec![("name", text(4097))]),
            object(vec![("unit", text(4097))]),
            object(vec![("note", text(1024 * 1024 + 1))]),
        ],
    );
    assert_eq!(check(&long), [Broken::TooLong; 4]);

    let twice = parsed(
        r#"{"events": [{"key": "a"}, {"key": "a"}], "labs": [{"key": "s"}, {"key": "s"}],
            "problems": [{"key": "p"}, {"key": "p"}], "upcoming": [{"key": "p"}]}"#,
    )
    .unwrap();
    assert_eq!(check(&twice), [Broken::KeyTwice; 3]);

    let empty = parsed(
        r#"{"events": [{"key": ""}, {"key": ""}], "labs": [{"key": " \t\u00a0"}], "problems": [{"key": ""}],
            "upcoming": [{}]}"#,
    )
    .unwrap();
    assert_eq!(check(&empty), [Broken::EmptyKey; 4]);

    let huge = Int::Big("9".repeat(400).into_boxed_str());
    let infinite = data(
        Vec::new(),
        vec![object(vec![(
            "pts",
            Value::Array(vec![
                Value::Float(f64::INFINITY),
                Value::Float(f64::NAN),
                Value::Int(huge),
            ]),
        )])],
    );
    assert_eq!(check(&infinite), [Broken::NotFinite; 3]);
}

fn result(test: &str, reported: &str, x: f64) -> LabResult {
    LabResult {
        t: "2026-01-02T12:00:00".to_owned(),
        test: test.to_owned(),
        x: Some(Number {
            value: x,
            whole: false,
        }),
        cmp: Comparator::None,
        reported: reported.to_owned(),
        unit: String::new(),
        range: String::new(),
        lo: None,
        hi: None,
        edge: Edge::None,
        flag: String::new(),
        kept: String::new(),
        panel: String::new(),
        lab: String::new(),
        loinc: String::new(),
        unread: Vec::new(),
    }
}

/// A lab spreadsheet's data is checked a part at a time, and says what its whole tree would
#[test]
fn a_lab_spreadsheets_data_is_checked_as_its_whole_tree_is() {
    let rows = [
        result(&"z".repeat(4097), "1", 1.0),
        result("Twice", "2", 2.0),
        result("Twice", "2", 2.0),
        result("Huge", &"9".repeat(1024 * 1024 + 1), f64::INFINITY),
    ];
    let names = LabNames::built_in();
    let built = || {
        let mut budget = Budget::new(Limits::default());
        Data::Labs(build(rows.to_vec(), "CSV", "sub", &names, &mut budget).unwrap())
    };
    let tree = Data::Value(built().node().into_value());
    let tree = check(&Read {
        data: tree,
        ..Read::default()
    });
    for found in [Broken::TooLong, Broken::KeyTwice, Broken::NotFinite] {
        assert!(tree.contains(&found), "{found:?}");
    }
    let read = Read {
        data: built(),
        ..Read::default()
    };
    assert_eq!(check(&read), tree);

    // short texts and finite numbers alone, which are checked without making any part
    let long = "\u{fc}".repeat(4097);
    let rows = [
        result(&long, "1", 1.0),
        LabResult {
            unit: long.clone(),
            ..result("Unit", "1", 1.0)
        },
        result("Twice", "2", 2.0),
        result("Twice", "2", 2.0),
    ];
    let built = || {
        let mut budget = Budget::new(Limits::default());
        Data::Labs(build(rows.to_vec(), "CSV", "sub", &names, &mut budget).unwrap())
    };
    let tree = check(&Read {
        data: Data::Value(built().node().into_value()),
        ..Read::default()
    });
    assert!(tree.contains(&Broken::TooLong) && tree.contains(&Broken::KeyTwice));
    let read = Read {
        data: built(),
        ..Read::default()
    };
    assert_eq!(check(&read), tree);
}

/// What check says of a lab spreadsheet's data, which is what it says of its whole tree
fn checked(rows: &[LabResult], source: &str, sub: &str) -> Vec<Broken> {
    let names = LabNames::built_in();
    let read = |whole: bool| {
        let mut budget = Budget::new(Limits::default());
        // an empty answer where there is none, which fails what is asserted of it
        let labs = build(rows.to_vec(), source, sub, &names, &mut budget).unwrap_or_default();
        let data = Data::Labs(labs);
        let data = if whole {
            Data::Value(data.node().into_value())
        } else {
            data
        };
        check(&Read {
            data,
            ..Read::default()
        })
    };
    let found = read(false);
    assert_eq!(found, read(true));
    found
}

/// Each text and number alone, so that none is passed over because another is found
#[test]
fn any_one_text_or_number_of_a_result_is_checked() {
    let long = "z".repeat(1024 * 1024 + 1);
    let texts: [fn(&mut LabResult) -> &mut String; 8] = [
        |r| &mut r.t,
        |r| &mut r.test,
        |r| &mut r.reported,
        |r| &mut r.unit,
        |r| &mut r.range,
        |r| &mut r.kept,
        |r| &mut r.panel,
        |r| &mut r.lab,
    ];
    for (at, field) in texts.into_iter().enumerate() {
        let mut row = result("Zorb", "1", 1.0);
        *field(&mut row) = long.clone();
        let found = checked(&[row], "CSV", "sub");
        assert!(found.contains(&Broken::TooLong), "text {at}");
    }
    let row = [result("Zorb", "1", 1.0)];
    assert!(checked(&row, &long, "sub").contains(&Broken::TooLong));
    assert!(checked(&row, "CSV", &long).contains(&Broken::TooLong));

    let endless = Some(Number {
        value: f64::INFINITY,
        whole: true,
    });
    let numbers: [fn(&mut LabResult) -> &mut Option<Number>; 3] =
        [|r| &mut r.x, |r| &mut r.lo, |r| &mut r.hi];
    for field in numbers {
        let mut row = result("Zorb", "1", 1.0);
        *field(&mut row) = endless;
        assert_eq!(checked(&[row], "CSV", "sub"), [Broken::NotFinite]);
    }
}

/// `check` has its rules in three places (import/check.rs): each rule broken here is found in all the ways it can be.
/// A rule added there gets its rows here.
#[test]
fn a_broken_rule_is_found_whichever_way_the_data_is_gone_through() {
    let long = "\u{fc}".repeat(4097);
    // short texts and finite numbers, so that the fields alone are read
    let names_and_keys = [
        ("a title", vec![result(&long, "1", 1.0)], Broken::TooLong),
        (
            "a unit",
            vec![LabResult {
                unit: long.clone(),
                ..result("Unit", "1", 1.0)
            }],
            Broken::TooLong,
        ),
        (
            "a key twice",
            vec![result("Twice", "2", 2.0); 2],
            Broken::KeyTwice,
        ),
    ];
    for (rule, mut rows, broken) in names_and_keys {
        // by the fields, and as the whole tree
        let mut found = checked(&rows, "CSV", "sub");
        assert!(found.contains(&broken), "{rule}");
        // an endless number, so that the data is walked part by part, and as the whole tree
        rows.push(result("Endless", "3", f64::INFINITY));
        found.push(Broken::NotFinite);
        assert_eq!(checked(&rows, "CSV", "sub"), found, "{rule}");
    }
    // what only a walk finds: the fields alone are never read where it can be
    let walked = [
        (
            result("Zorb", &"9".repeat(1024 * 1024 + 1), 1.0),
            Broken::TooLong,
        ),
        (result("Zorb", "1", f64::INFINITY), Broken::NotFinite),
    ];
    for (row, broken) in walked {
        assert!(checked(&[row], "CSV", "sub").contains(&broken));
    }
}

/// What 0.4.2's `kinds.TIME` takes (`true`) and refuses, as Python answers it
const TIMES: &[(&str, bool)] = &[
    // a year, or a year and month, alone
    ("2025", true),
    ("2025-03", true),
    ("0000", false),
    ("2025-13", false),
    ("2025-00", false),
    ("20a5", false),
    ("2025-3", false),
    ("2025/03", false),
    ("+025", false),
    (" 025", false),
    ("2025-+3", false),
    ("\u{662}\u{660}\u{662}\u{665}", false),
    // a day
    ("2025-03-14", true),
    ("2024-02-29", true),
    ("2025-02-29", false),
    ("0000-01-01", false),
    ("20250314", false),
    ("2025-W11-5", false),
    ("2025-03-14 ", false),
    ("2025-03-14Z", false),
    ("2025-03-14+01:00", false),
    ("", false),
    // and a time of day
    ("2025-03-14T08:30", true),
    ("2025-03-14 08:30", true),
    ("2025-03-14t08:30", false),
    ("2025-03-14T08", false),
    ("2025-03-14T0830", false),
    ("2025-03-14T0a:00", false),
    ("2025-03-14T0::00", false),
    ("2025-03-14T08:30+00:0:", false),
    ("2025-03-14T08:30+0a:00", false),
    ("2025-03-14T23:59:59", true),
    ("2025-03-14T24:00", false),
    ("2025-03-14T08:60", false),
    ("2025-03-14T08:30:60", false),
    ("2025-03-14T08:30:00.1", true),
    ("2025-03-14T08:30:00.123456789", true),
    ("2025-03-14T08:30:00.", false),
    ("2025-03-14T08:30.5", false),
    ("2025-03-14T08:30:00\n", false),
    // and an offset, under a day either way, its minutes counted whatever they say
    ("2025-03-14T08:30Z", true),
    ("2025-03-14T08:30z", false),
    ("2025-03-14T08:30+01", false),
    ("2025-03-14T08:30+01:00x", false),
    ("2025-03-14T08:30+0100", true),
    ("2025-03-14T08:30:00.5-2359", true),
    ("2025-03-14T08:30:00+23:59", true),
    ("2025-03-14T08:30:00+02:60", true),
    ("2025-03-14T08:30:00+22:99", true),
    ("2025-03-14T08:30:00+23:60", false),
    ("2025-03-14T08:30:00+24:00", false),
    ("2025-03-14T08:30:00-24:00", false),
    ("2025-03-14T08:30:00+25:00", false),
    ("2025-03-14T08:30:00+99:99", false),
];

/// A point's time in numbers and in text; an event's may be any text
#[test]
fn a_time_is_held_to_what_0_4_2_reads() {
    for &(t, taken) in TIMES {
        let time = || Value::Str(t.to_owned());
        let point = || Value::Array(vec![Value::Array(vec![time(), Value::Float(1.0)])]);
        let expected: &[Broken] = if taken { &[] } else { &[Broken::NotATime] };
        for part in ["pts", "txt"] {
            let read = data(Vec::new(), vec![object(vec![(part, point())])]);
            assert_eq!(check(&read), expected, "{part} {t:?}");
        }
        let read = data(vec![object(vec![("t", time())])], Vec::new());
        assert_eq!(check(&read), [], "event {t:?}");
    }
}

/// A point has a time, as text; a point that is no list is another rule
#[test]
fn a_point_without_a_time_that_is_text_has_none() {
    let series = |points: Vec<Value>| {
        data(
            Vec::new(),
            vec![object(vec![("pts", Value::Array(points))])],
        )
    };
    let five = Value::Int(Int::Small(5));
    for first in [Some(five.clone()), Some(Value::Null), None] {
        let point = Value::Array(first.into_iter().collect());
        assert_eq!(check(&series(vec![point])), [Broken::NotATime]);
    }
    assert_eq!(check(&series(vec![five])), []);
}

fn at(t: &str, test: &str, x: Option<f64>) -> LabResult {
    let number = result(test, "1", x.unwrap_or_default()).x;
    LabResult {
        t: t.to_owned(),
        x: x.and(number),
        ..result(test, "1", 1.0)
    }
}

/// A lab spreadsheet's times, by the fields, a part at a time and as the whole tree
#[test]
fn a_lab_spreadsheets_times_are_checked() {
    let good = "2025-03-14T08:30:00+23:59";
    let bad = "2025-03-14T08:30:00+24:00";
    assert_eq!(checked(&[at(good, "Zorb", Some(1.0))], "CSV", "sub"), []);
    // its point, in numbers and in text
    for x in [Some(1.0), None] {
        let found = checked(&[at(bad, "Zorb", x)], "CSV", "sub");
        assert_eq!(found, [Broken::NotATime], "{x:?}");
    }
    // one of two results
    let later = "2025-03-14T09:00:00+99:99";
    let rows = [at(good, "Zorb", Some(1.0)), at(later, "Blee", Some(2.0))];
    assert_eq!(checked(&rows, "CSV", "sub"), [Broken::NotATime]);
}

/// Names and units, then keys, then times, then the walk's
#[test]
fn every_kind_of_problem_is_said_in_one_order() {
    let events = vec![object(vec![
        ("x", Value::Float(f64::INFINITY)),
        ("title", text(4097)),
        ("key", Value::Str(String::new())),
    ])];
    let point = Value::Array(vec![Value::Str("2025-13".to_owned())]);
    let labs = vec![object(vec![("pts", Value::Array(vec![point]))])];
    let order = [
        Broken::TooLong,
        Broken::EmptyKey,
        Broken::NotATime,
        Broken::NotFinite,
    ];
    assert_eq!(check(&data(events, labs)), order);
}

// ---------------------------------------------------------------- 0.4.2's whole check, in its sentences

fn problems(json: &str, files: &[&str], imports: bool) -> Vec<String> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    let data = read(json, &options).map(|r| r.value).unwrap_or(Value::Null);
    let files = files.iter().copied().collect();
    let mut b = Budget::new(Limits::default());
    check_data(&data, Some(&files), imports, Edition::Server, &mut b)
        .unwrap_or_default()
        .iter()
        .map(|p| p.said().to_owned())
        .collect()
}

const PARTS: &str = r#""details": {}, "labs": [], "costs": []"#;

#[test]
fn the_shape_is_said() {
    assert_eq!(
        problems("5", &[], false),
        [r#"parse() must return {"data": {...}, "warnings": [...]}"#]
    );
    assert_eq!(
        problems(r#"{"events": {}, "details": {}, "labs": []}"#, &[], false),
        ["data['events'] must be a list", "data has no 'costs'"]
    );
}

#[test]
fn a_document_has_to_be_in_the_upload() {
    let data = format!(
        r#"{{"events": [{{"id": 1, "t": "2026", "k": "document", "title": "x"}}], {PARTS}}}"#
    )
    .replace(
        r#""details": {}"#,
        r##""details": {"1": {"type": "file", "url": "a/b.pdf#page=2"}}"##,
    );
    assert_eq!(problems(&data, &["a/b.pdf"], false), Vec::<String>::new());
    assert_eq!(
        problems(&data, &["b.pdf"], false),
        ["document 'a/b.pdf' isn't in the upload"]
    );
}

#[test]
fn keys_must_be_unique() {
    let event = |id: u32, imp: u32| {
        format!(
            r#"{{"id": {id}, "imp": {imp}, "t": "2026", "k": "visit", "title": "x", "key": "k"}}"#
        )
    };
    let two = format!(
        r#"{{"events": [{}, {}], {PARTS}}}"#,
        event(1, 1),
        event(2, 2)
    );
    assert_eq!(
        problems(&two, &[], false),
        ["event 2: key 'k' is used twice"]
    );
    assert_eq!(problems(&two, &[], true), Vec::<String>::new());
    let many: Vec<String> = (0..5001).map(|i| event(i, i)).collect();
    let many = format!(r#"{{"events": [{}], {PARTS}}}"#, many.join(","));
    assert_eq!(
        problems(&many, &[], true),
        ["event 5000: key 'k' is shared by more than 5,000 imports"]
    );
}

#[test]
fn an_importer_cant_bring_what_it_may_not() {
    let importer = |name: &str| IMPORTERS.iter().find(|i| i.name == name);
    let brings = |name: &str, json: &str| {
        let read = parsed(json);
        match (importer(name), read) {
            (Some(i), Some(read)) => beyond(i, &read.data),
            _ => panic!("{name}"),
        }
    };
    let lab = r#"{"events": [{"k": "lab"}], "details": {}, "labs": [{}], "costs": []}"#;
    assert!(!brings("csv", lab));
    assert!(brings("uhc", lab), "a kind it never brings");
    assert!(
        brings("payments-qif", lab),
        "payments bring no events or labs"
    );
    let paid = r#"{"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {}}"#;
    assert!(!brings("payments-qif", paid));
    assert!(brings("csv", paid), "a part it never brings");
    assert!(!brings("ccda", paid));
    assert!(!brings("sanguity", paid));
    let costs = r#"{"events": [], "details": {}, "labs": [], "costs": [{}], "outOfPocket": {}}"#;
    assert!(brings("payments-ofx", costs));
    assert!(
        brings("ccda", r#"{"events": [], "watch": {}}"#),
        "C-CDA has no watch"
    );
}
