//! A table of calls: a function's name, its arguments as a JSON list, and what Python gives for them, or `!` where it
//! refuses them. Read by the tests of the marks, the timed keys and the prints.

use pycompat::json::{self, Options, Value};

/// What a call gave: a value, or None for a refusal
pub type Said = Option<Value>;

pub fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

pub fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

pub fn text(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

pub fn gave(s: String) -> Said {
    Some(Value::Str(s))
}

/// Every row of `name` gives what Python gave, and there are `rows` of them. `call` is None for a row it can't read.
pub fn check(table: &str, name: &str, rows: usize, call: impl Fn(&[Value]) -> Option<Said>) {
    let mut found = 0;
    let mut differ = Vec::new();
    for (at, line) in table.lines().enumerate() {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            continue;
        }
        found += 1;
        let expected: Option<Said> = columns.clone().nth(1).and_then(|said| {
            if said == "!" {
                Some(None)
            } else {
                read(said).map(Some)
            }
        });
        let args = columns.next().and_then(read);
        let got = args.as_ref().and_then(list).and_then(&call);
        if expected.is_none() || got != expected {
            differ.push(at + 1);
        }
    }
    assert_eq!(found, rows, "rows of {name}");
    assert!(
        differ.is_empty(),
        "{name}: {} rows differ from Python's, the first at {:?}",
        differ.len(),
        differ.iter().take(5).collect::<Vec<_>>()
    );
}
