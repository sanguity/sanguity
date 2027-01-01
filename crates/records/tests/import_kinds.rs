//! The kinds of value a record's fields hold, against what 0.4.2 says of `tests/odd_records.py`'s records
//! (`python3 tools/pycompat_data.py kinds_wrong`)

use pycompat::json::{self, Int, Object, Options, Value};
use records::Edition;
use records::import::kinds::{
    COST, DETAIL, EVENT, FIELDS, KEPT, Kind, META, POINT, SERIES, TEXT_POINT, WATCH, wrong,
};

const TABLE: &str = include_str!("data/kinds_wrong.tsv");

fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

/// The first two of a list
fn pair(v: &Value) -> Option<(&Value, &Value)> {
    match list(v)? {
        [a, b] => Some((a, b)),
        _ => None,
    }
}

/// The rows of `name`: their line numbers, arguments and what Python says; a row that can't be read is left out, which
/// the count of rows shows
fn rows(name: &str) -> impl Iterator<Item = (usize, Value, Value)> {
    TABLE.lines().enumerate().filter_map(move |(at, line)| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        let args = read(columns.next()?)?;
        Some((at + 1, args, read(columns.next()?)?))
    })
}

/// Whether both editions say of `data` what Python does: `[server's, phone's]`, the phone's null where it is the same
fn says(data: &Value, said: &Value) -> bool {
    let Some((server, phone)) = pair(said) else {
        return false;
    };
    let phone = if *phone == Value::Null { server } else { phone };
    let sentences =
        |edition| Value::Array(wrong(data, edition).into_iter().map(Value::Str).collect());
    sentences(Edition::Server) == *server && sentences(Edition::Phone) == *phone
}

/// Puts `value` at `path` in `data`, and gives what was there; None where there is no such place
fn put(data: &mut Value, path: &[Value], value: Value) -> Option<Value> {
    let Some((step, rest)) = path.split_first() else {
        return Some(std::mem::replace(data, value));
    };
    let inner = match (data, step) {
        (Value::Object(map), Value::Str(key)) => map.get_mut(key)?,
        (Value::Array(items), Value::Int(Int::Small(i))) => {
            items.get_mut(usize::try_from(*i).ok()?)?
        }
        _ => return None,
    };
    put(inner, rest, value)
}

#[test]
fn kinds_wrong_matches() {
    let mut differ = Vec::new();
    let mut count = 0;
    for (at, args, said) in rows("data") {
        count += 1;
        if !list(&args)
            .and_then(<[Value]>::first)
            .is_some_and(|d| says(d, &said))
        {
            differ.push(at);
        }
    }
    assert_eq!(count, 76);

    let (_, _, mut whole) = rows("whole").next().unwrap();
    assert!(wrong(&whole, Edition::Phone).is_empty());
    let mut count = 0;
    for (at, args, said) in rows("put") {
        count += 1;
        let (path, values) = pair(&args).unwrap();
        let path = list(path).unwrap();
        for (value, said) in list(values).unwrap().iter().zip(list(&said).unwrap()) {
            let was = put(&mut whole, path, value.clone()).unwrap();
            if !says(&whole, said) {
                differ.push(at);
            }
            put(&mut whole, path, was).unwrap();
        }
    }
    assert_eq!(count, 2671);
    differ.truncate(5);
    assert!(
        differ.is_empty(),
        "lines that differ from Python's: {differ:?}"
    );
}

#[test]
fn every_part_has_its_kinds() {
    let parts: Vec<&str> = FIELDS.iter().map(|(part, _)| *part).collect();
    assert_eq!(
        parts,
        [
            "event",
            "detail",
            "series",
            "point",
            "text point",
            "cost",
            "watch",
            "meta"
        ]
    );
}

/// "place: kind" for `kind` at `at` and for each place under it, as the table's maker writes them
fn places(kind: Kind, at: &str, out: &mut Vec<String>) {
    let name = match kind {
        Kind::Items(_) | Kind::Alone(_) => "Items".to_owned(),
        Kind::Once(_) => "Once".to_owned(),
        Kind::Row(row) => format!("Row must={:?}", row.must),
        Kind::Fields(_) => "Fields".to_owned(),
        Kind::Named(_) => "Named".to_owned(),
        Kind::Phones(_) => "Phones".to_owned(),
        plain => format!("{plain:?}"),
    };
    out.push(format!("{at}: {name}"));
    match kind {
        Kind::Items(of) | Kind::Alone(of) | Kind::Once(of) => places(*of, &format!("{at}[]"), out),
        Kind::Named(of) => places(*of, &format!("{at}.*"), out),
        Kind::Phones(of) => places(*of, &format!("{at}(phone)"), out),
        Kind::Row(row) => {
            for (name, of) in row.cells {
                places(*of, &format!("{at}.{name}"), out);
            }
        }
        Kind::Fields(fields) => {
            for (name, of) in fields.fields {
                places(*of, &format!("{at}.{name}"), out);
            }
            // for one `type`: its own fields in the others' places, and those it adds after them
            for (value, more) in fields.by {
                let mut merged = fields.fields.to_vec();
                for (name, of) in *more {
                    match merged.iter_mut().find(|(had, _)| had == name) {
                        Some(had) => had.1 = *of,
                        None => merged.push((name, *of)),
                    }
                }
                for (name, of) in merged {
                    places(of, &format!("{at}(type={value}).{name}"), out);
                }
            }
        }
        _ => {}
    }
}

#[test]
fn every_field_is_of_the_kind_pythons_is() {
    let mut got = Vec::new();
    for (part, kind) in FIELDS {
        places(*kind, part, &mut got);
    }
    for (part, kind) in KEPT {
        places(*kind, &format!("kept {part}"), &mut got);
    }
    let python: Vec<String> = rows("field")
        .map(|(_, _, said)| match said {
            Value::Str(s) => s,
            _ => String::new(),
        })
        .collect();
    assert_eq!(python.len(), 638);
    let first = got.iter().zip(&python).find(|(got, python)| got != python);
    assert_eq!(first, None, "the first field that differs");
    assert_eq!(got.len(), python.len());
}

#[test]
fn each_part_has_a_constant_of_its_own() {
    let parts = [EVENT, DETAIL, SERIES, POINT, TEXT_POINT, COST, WATCH, META];
    assert_eq!(parts.len(), FIELDS.len());
    for (kind, (part, of)) in parts.into_iter().zip(FIELDS) {
        let (mut got, mut want) = (Vec::new(), Vec::new());
        places(kind, part, &mut got);
        places(*of, part, &mut want);
        assert_eq!(got, want);
    }
}

#[test]
fn an_id_or_a_key_is_quoted_to_its_first_4096_characters() {
    let long = "é".repeat(5000);
    let cut = "é".repeat(4096);
    let event = Value::Object(Object::from([
        ("id", Value::Str(long.clone())),
        ("sub", Value::Bool(true)),
    ]));
    let detail = Value::Object(Object::from([("note", Value::Bool(true))]));
    let mut details = Object::new();
    details.insert(long, detail);
    let data = Value::Object(Object::from([
        ("events", Value::Array(vec![event])),
        ("details", Value::Object(details)),
    ]));
    assert_eq!(
        wrong(&data, Edition::Server),
        [
            format!("event '{cut}': its sub must be text"),
            format!("details['{cut}']: its note must be text"),
        ]
    );
}
