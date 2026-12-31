//! The canonical form of an answer, against what the recorder writes (`python3 tools/pycompat_data.py recorder_canon`),
//! and a whole answer by hand.

#[path = "../examples/import/canon.rs"]
mod canon;
mod quoted;

use canon::{Canon, dumps};
use pycompat::json::{Options, Value, read};
use quoted::unquoted;

const TABLE: &str = include_str!("data/recorder_canon.tsv");

fn parsed(json: &str) -> Option<Value> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Some(read(json, &options).ok()?.value)
}

fn text(v: &Value) -> Option<String> {
    match v {
        Value::Str(s) => Some(s.clone()),
        _ => None,
    }
}

fn items(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

/// What the line's input is, written; None for a line that isn't as the table's maker writes one
fn written(kind: &str, input: &Value) -> Option<String> {
    let answer = match kind {
        "value" => Canon::Value(input),
        "set" => Canon::Set(items(input)?.iter().map(Canon::Value).collect()),
        "check" => Canon::Check(text(input)?),
        "notread" => match items(input)? {
            [said, file, Value::Bool(why)] => Canon::NotRead {
                text: text(said)?,
                file: text(file)?,
                why: *why,
            },
            _ => return None,
        },
        "refused" => match items(input)? {
            [kind, words] => Canon::Refused {
                kind: if text(kind)? == "ValueError" {
                    "ValueError"
                } else {
                    "UnicodeDecodeError"
                },
                words: text(words)?,
            },
            _ => return None,
        },
        _ => return None,
    };
    Some(dumps(&answer))
}

#[test]
fn canon_is_the_recorders() {
    let mut kinds = std::collections::BTreeSet::new();
    for line in TABLE.lines() {
        let fields: Vec<String> = line.split('\t').map(|f| unquoted(f).unwrap()).collect();
        let [kind, input, python] = fields.as_slice() else {
            panic!("not three fields");
        };
        kinds.insert(kind.clone());
        let rust = written(kind, &parsed(input).unwrap()).unwrap();
        assert_eq!(&rust, python, "{kind} {input}");
    }
    assert_eq!(kinds.len(), 5);
    assert!(TABLE.lines().count() > 50);
}

#[test]
fn an_answers_own_parts_are_written_like_values() {
    let answer = Canon::Object(vec![
        ("~a".to_owned(), Canon::Null),
        ("yes".to_owned(), Canon::Bool(true)),
        ("n".to_owned(), Canon::Int(-3)),
        ("x".to_owned(), Canon::Float(1e16)),
        (
            "s".to_owned(),
            Canon::Array(vec![Canon::Str("\u{7f}".to_owned())]),
        ),
        ("none".to_owned(), Canon::Set(Vec::new())),
    ]);
    assert_eq!(
        dumps(&answer),
        "{\n \"~~a\": null,\n \"yes\": true,\n \"n\": -3,\n \"x\": 1e+16,\n \"s\": [\n  \"\\u007f\"\n ],\n \"none\": {\n  \"~set\": []\n }\n}\n"
    );
}
