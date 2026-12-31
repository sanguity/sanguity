//! The canonical form of an answer, against what the recorder writes (`python3 tools/pycompat_data.py recorder_canon`),
//! and a whole answer by hand.

#[path = "../examples/import/canon.rs"]
mod canon;
mod quoted;

use canon::{Canon, dumps};
use pycompat::json::{Options, Value, read};
use quoted::unquoted;
use records::import::{Budget, Data, Limits};
use records::labs::build::build;
use records::labs::names::LabNames;
use records::labs::number::Comparator;
use records::labs::ranges::Edge;
use records::labs::row::LabResult;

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
    let held = Data::Value(input.clone());
    let answer = match kind {
        "value" => Canon::Data(&held),
        "set" => {
            let parts: Vec<Data> = items(input)?.iter().cloned().map(Data::Value).collect();
            return Some(dumps(&Canon::Set(parts.iter().map(Canon::Data).collect())));
        }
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

/// Written a part at a time, the data is the text its whole tree is
#[test]
fn data_is_written_like_its_whole_tree() {
    let held = parsed(r#"{"~a": [1, {}], "b": []}"#).unwrap();
    let row = LabResult {
        t: "2026-01-02T12:00:00".to_owned(),
        test: "Zorb".to_owned(),
        x: None,
        cmp: Comparator::None,
        reported: "neg".to_owned(),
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
    };
    let mut budget = Budget::new(Limits::default());
    let names = LabNames::built_in();
    let labs = build(vec![row], "CSV", "sub", &names, &mut budget).unwrap();
    for data in [Data::Value(held), Data::Labs(labs)] {
        let tree = Data::Value(data.node().into_value());
        assert_eq!(dumps(&Canon::Data(&data)), dumps(&Canon::Data(&tree)));
    }
}
