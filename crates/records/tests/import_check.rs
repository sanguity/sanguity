//! What a parse returns, held to what the app can load.

use indexmap::IndexMap;
use pycompat::json::{Int, Options, Value, read};
use records::import::{Broken, Read, check};

/// A parse whose data is this JSON; None if it isn't JSON
fn parsed(json: &str) -> Option<Read> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Some(Read {
        data: read(json, &options).ok()?.value,
        ..Read::default()
    })
}

fn object(pairs: Vec<(&str, Value)>) -> Value {
    Value::Object(
        pairs
            .into_iter()
            .map(|(k, v)| (k.to_owned(), v))
            .collect::<IndexMap<_, _>>(),
    )
}

fn text(n: usize) -> Value {
    Value::Str("\u{fc}".repeat(n))
}

fn data(events: Vec<Value>, labs: Vec<Value>) -> Read {
    Read {
        data: object(vec![
            ("events", Value::Array(events)),
            ("labs", Value::Array(labs)),
        ]),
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
