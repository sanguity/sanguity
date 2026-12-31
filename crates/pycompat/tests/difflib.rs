//! `ratio` and `close_matches` against what Python's difflib said (`python3 tools/pycompat_data.py difflib`).

mod quoted;

use pycompat::difflib::{close_matches, ratio};
use pycompat::float_repr;
use pycompat::json::{Int, Options, Value, read};
use quoted::unquoted;

const TABLE: &str = include_str!("data/difflib.tsv");

fn value(json: &str) -> Option<Value> {
    const NESTED: Options = Options {
        max_depth: 1,
        keep_decimals: false,
    };
    let read = read(json, &NESTED).ok()?;
    (!read.mended).then_some(read.value)
}

fn list(json: &str) -> Option<Vec<Value>> {
    match value(json)? {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn number(value: &Value) -> Option<usize> {
    match value {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(),
        _ => None,
    }
}

#[test]
fn difflib_matches_python() {
    let (mut ratios, mut closes) = (0, 0);
    for line in TABLE.lines() {
        match line.split('\t').collect::<Vec<_>>()[..] {
            ["ratio", a, b, python] => {
                let (a, b) = (unquoted(a).unwrap(), unquoted(b).unwrap());
                assert_eq!(
                    float_repr(ratio(&a, &b)),
                    unquoted(python).unwrap(),
                    "{a:?} {b:?}"
                );
                ratios += 1;
            }
            ["close", word, of, n, cutoff, places] => {
                let word = unquoted(word).unwrap();
                let of: Vec<String> = list(of)
                    .unwrap()
                    .into_iter()
                    .map(|v| match v {
                        Value::Str(s) => s,
                        _ => panic!("not a string"),
                    })
                    .collect();
                let of: Vec<&str> = of.iter().map(String::as_str).collect();
                let cutoff = match value(cutoff).unwrap() {
                    Value::Float(x) => x,
                    _ => panic!("not a float"),
                };
                let wanted: Vec<usize> = list(places)
                    .unwrap()
                    .iter()
                    .map(|v| number(v).unwrap())
                    .collect();
                let n = number(&value(n).unwrap()).unwrap();
                assert_eq!(
                    close_matches(&word, &of, n, cutoff),
                    wanted,
                    "{word:?} {of:?} {cutoff}"
                );
                closes += 1;
            }
            _ => panic!("a line of another kind: {line}"),
        }
    }
    assert_eq!((ratios, closes), (1500, 500));
}
