//! What a parse returns, held to what the app can load.

use pycompat::json::{Int, Object, Options, Value, read};
use records::import::{Broken, Budget, Data, Limits, Read, check};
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
