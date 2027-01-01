//! JSON and `str()` against the tables Python wrote (`python3 tools/pycompat_data.py json_read`, `json_write`,
//! `py_str`; each tool's module says its table's cells).

use std::time::{Duration, Instant};

use proptest::prelude::*;
use pycompat::json::{
    Int, JsonError, Key, Kind, More, NonFinite, Object, Options, ReadError, Style, Value, py_str,
    read, read_with, write,
};

const READ: &str = include_str!("data/json_read.tsv");
const READ_ROWS: usize = 400;
const WRITE: &str = include_str!("data/json_write.tsv");
const WRITE_ROWS: usize = 200;
const STR: &str = include_str!("data/py_str.tsv");
const STR_ROWS: usize = 600;

const PLAIN: Options = Options {
    max_depth: 512,
    keep_decimals: false,
};
const KEPT: Options = Options {
    max_depth: 512,
    keep_decimals: true,
};

/// A JSON string's text, or None if it isn't one
fn json_string(cell: &str) -> Option<String> {
    let mut chars = cell.strip_prefix('"')?.strip_suffix('"')?.chars();
    let mut units: Vec<u16> = Vec::new();
    while let Some(c) = chars.next() {
        let c = match c {
            '\\' => match chars.next()? {
                'b' => '\u{8}',
                'f' => '\u{c}',
                'n' => '\n',
                'r' => '\r',
                't' => '\t',
                'u' => {
                    let hex: String = chars.by_ref().take(4).collect();
                    units.push(u16::from_str_radix(&hex, 16).ok()?);
                    continue;
                }
                other @ ('"' | '\\' | '/') => other,
                _ => return None,
            },
            '"' => return None,
            other => other,
        };
        units.extend_from_slice(c.encode_utf16(&mut [0; 2]));
    }
    String::from_utf16(&units).ok()
}

/// The string in a cell that must hold one
fn string(cell: &str) -> String {
    let text = json_string(cell);
    assert!(text.is_some(), "a cell isn't a JSON string");
    text.unwrap_or_default()
}

/// Every line's cells, after checking how many lines there are
fn rows(table: &'static str, count: usize) -> Vec<Vec<&'static str>> {
    let rows: Vec<Vec<&str>> = table
        .lines()
        .map(|line| line.split('\t').collect())
        .collect();
    assert_eq!(rows.len(), count);
    rows
}

fn none_differ(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// The texts of the decimals in a value, in order, each one checked against its float
fn decimals(value: &Value, out: &mut Vec<String>) {
    match value {
        Value::Decimal(float, text) => {
            let parsed = text.parse::<f64>().map(f64::to_bits);
            assert_eq!(parsed, Ok(float.to_bits()));
            out.push(format!("\"{text}\""));
        }
        Value::Array(items) => items.iter().for_each(|item| decimals(item, out)),
        Value::Object(map) => map.values().for_each(|item| decimals(item, out)),
        _ => {}
    }
}

/// None where the row is as Python has it
fn read_difference(cells: &[&str]) -> Option<String> {
    let text = string(cells.first()?);
    let plain = read(&text, &PLAIN);
    let kept = read(&text, &KEPT);
    match cells {
        [_, "!"] => (plain.is_ok() || kept.is_ok()).then(|| "Python refuses it".to_owned()),
        [_, written, mended, floats, repeated] => {
            let (Ok(plain), Ok(kept)) = (plain, kept) else {
                return Some("Python reads it".to_owned());
            };
            let python = string(written);
            let lone = *mended == "1";
            let mut found = Vec::new();
            decimals(&kept.value, &mut found);
            let found = format!("[{}]", found.join(", "));
            let style = Style {
                ascii: true,
                sort_keys: false,
                compact: false,
            };
            let rust = write(&plain.value, style);
            if rust != python || write(&kept.value, style) != python {
                Some(format!("Python {python:?}, Rust {rust:?}"))
            } else if plain.mended != lone || kept.mended != lone {
                Some(format!("mended: Python {lone}"))
            } else if plain.repeated != (*repeated == "1") || kept.repeated != plain.repeated {
                Some(format!("repeated: Python {repeated}"))
            } else {
                (found != *floats).then(|| format!("floats: Python {floats}, Rust {found}"))
            }
        }
        _ => Some("not a row".to_owned()),
    }
}

#[test]
fn json_read_matches_python() {
    let differ: Vec<String> = rows(READ, READ_ROWS)
        .iter()
        .enumerate()
        .filter_map(|(at, cells)| Some(format!("row {}: {}", at + 1, read_difference(cells)?)))
        .collect();
    none_differ(&differ);
}

#[test]
fn json_write_matches_python() {
    let mut differ = Vec::new();
    for (at, cells) in rows(WRITE, WRITE_ROWS).iter().enumerate() {
        assert_eq!(cells.len(), 9);
        let Some((input, outputs)) = cells.split_first() else {
            continue;
        };
        let value = read(&string(input), &PLAIN).map(|read| read.value);
        for (n, python) in outputs.iter().enumerate() {
            let style = Style {
                ascii: n & 4 == 0,
                sort_keys: n & 1 != 0,
                compact: n & 2 != 0,
            };
            let python = string(python);
            let rust = value.as_ref().map(|value| write(value, style));
            if rust.as_ref() != Ok(&python) {
                differ.push(format!(
                    "row {} style {n}: Python {python:?}, Rust {rust:?}",
                    at + 1
                ));
            }
        }
    }
    none_differ(&differ);
}

#[test]
fn py_str_matches_python() {
    let mut differ = Vec::new();
    for (at, cells) in rows(STR, STR_ROWS).iter().enumerate() {
        assert_eq!(cells.len(), 2);
        let [input, python] = cells.as_slice() else {
            continue;
        };
        let python = string(python);
        for options in [PLAIN, KEPT] {
            let rust = read(&string(input), &options).map(|read| py_str(&read.value));
            if rust.as_ref() != Ok(&python) {
                differ.push(format!("row {}: Python {python:?}, Rust {rust:?}", at + 1));
            }
        }
    }
    none_differ(&differ);
}

fn value_of(text: &str, options: &Options) -> Result<Value, JsonError> {
    read(text, options).map(|read| read.value)
}

fn refused(text: &str, options: &Options) -> Option<(Kind, usize)> {
    read(text, options)
        .err()
        .map(|error| (error.kind, error.at))
}

fn deep(open: &str, inside: &str, close: &str, levels: usize) -> String {
    format!("{}{inside}{}", open.repeat(levels), close.repeat(levels))
}

#[test]
fn depth_past_the_limit_is_an_error() {
    let at = |max_depth| Options {
        max_depth,
        keep_decimals: false,
    };
    // each of these: a level's opening, what stands in the deepest, its closing
    for (open, inside, close) in [("[", "", "]"), ("[", "1", "]"), ("{\"a\":", "1", "}")] {
        assert!(read(&deep(open, inside, close, 100), &at(100)).is_ok());
        assert_eq!(
            refused(&deep(open, inside, close, 101), &at(100)),
            Some((Kind::TooDeep, 100 * open.len()))
        );
        // 512 at most, whatever is asked for
        assert!(read(&deep(open, inside, close, 512), &at(usize::MAX)).is_ok());
        assert_eq!(
            refused(&deep(open, inside, close, 513), &at(usize::MAX)),
            Some((Kind::TooDeep, 512 * open.len()))
        );
    }
    // an empty array or object is a level too
    assert_eq!(refused("[{}]", &at(1)), Some((Kind::TooDeep, 1)));
    assert_eq!(refused("[]", &at(0)), Some((Kind::TooDeep, 0)));
    assert!(read("1", &at(0)).is_ok());
    // neighbours don't add up, and a bracket in a string is none
    assert!(read("[[],[],{},\"[[[[\"]", &at(2)).is_ok());
    assert_eq!(
        refused(&"[".repeat(1_000_000), &at(100)),
        Some((Kind::TooDeep, 100))
    );
    assert_eq!(
        refused(&deep("{\"a\":[", "", "]}", 500_000), &at(512)),
        Some((Kind::TooDeep, 256 * 6))
    );
}

#[test]
fn dropping_a_deep_value_is_safe() {
    // a thread with a quarter of the usual stack, in a debug build, where frames are largest
    let small = std::thread::Builder::new().stack_size(512 * 1024);
    let done = small.spawn(|| {
        // arrays, objects and both in turn, each 512 deep
        let shapes = [
            ("[", "]", 512),
            ("{\"a\":", "}", 512),
            ("[{\"a\":", "}]", 256),
            ("{\"a\":[", "]}", 256),
        ];
        for (open, close, times) in shapes {
            let text = deep(open, "1", close, times);
            let value = value_of(&text, &PLAIN);
            assert!(value.is_ok());
            let value = value.unwrap_or(Value::Null);
            let style = Style {
                ascii: true,
                sort_keys: true,
                compact: true,
            };
            assert_eq!(write(&value, style), text);
            assert!(!py_str(&value).is_empty());
            let copy = value.clone();
            assert!(copy == value);
            drop(value);
            assert_eq!(write(&copy, style), text);
            drop(copy);
            // what was built of a text that then fails is dropped too
            assert!(read(&format!("{}x", open.repeat(times)), &PLAIN).is_err());
            assert!(read(&open.repeat(1_000_000), &PLAIN).is_err());
        }
    });
    assert!(done.is_ok_and(|thread| thread.join().is_ok()));
}

#[test]
fn mended_says_so() {
    let mended = |text| read(text, &PLAIN).map(|read| (read.mended, read.value));
    assert_eq!(
        mended("\"a\\ud800\""),
        Ok((true, Value::Str("a\u{fffd}".to_owned())))
    );
    assert_eq!(
        mended("\"\\ud83d\\ude00\""),
        Ok((false, Value::Str("\u{1f600}".to_owned())))
    );
    assert_eq!(
        mended("\"\\ufffd\""),
        Ok((false, Value::Str("\u{fffd}".to_owned())))
    );
    // two keys that become one by mending: the last value, in the first one's place
    let one = Object::from([
        ("\u{fffd}".to_owned(), Value::Int(Int::Small(3))),
        ("b".to_owned(), Value::Int(Int::Small(2))),
    ]);
    let got = read("{\"\\ud800\":1,\"b\":2,\"\\udc00\":3}", &PLAIN);
    assert!(got.as_ref().is_ok_and(|read| read.mended));
    let got = got.map(|read| read.value);
    assert_eq!(
        got.as_ref().map(py_str),
        Ok(py_str(&Value::Object(one.clone())))
    );
    assert_eq!(got, Ok(Value::Object(one)));
    // said even where the value that held it is replaced
    assert!(read("{\"a\":\"\\ud800\",\"a\":1}", &PLAIN).is_ok_and(|read| read.mended));
}

#[test]
fn repeated_says_so() {
    let repeated = |text: &str| read(text, &PLAIN).map(|read| read.repeated);
    for twice in [
        r#"{"a":1,"a":1}"#,
        r#"{"a":1,"b":2,"\u0061":3}"#,
        r#"[0,{"x":[{"k":{},"k":[]}]},{"k":2}]"#,
        r#"{"a":{"b":1,"b":2},"c":3}"#,
        // one by mending, though Python has two
        r#"{"\ud800":1,"\udc00":2}"#,
        r#"{"\ud800":1,"\ufffd":2}"#,
    ] {
        assert_eq!(repeated(twice), Ok(true), "{twice}");
    }
    for once in [
        "1",
        "{}",
        r#"["a","a"]"#,
        r#"{"a":{"a":1},"b":{"a":1}}"#,
        r#"[{"a":1},{"a":1}]"#,
        r#"{"a":1,"A":2}"#,
        r#"{"a":"\ud800"}"#,
    ] {
        assert_eq!(repeated(once), Ok(false), "{once}");
    }
}

#[test]
fn whole_numbers_and_floats_stay_apart() {
    let small = |n| Ok(Value::Int(Int::Small(n)));
    let big = |text: &str| Ok(Value::Int(Int::Big(text.into())));
    assert_eq!(value_of("-0", &PLAIN), small(0));
    assert_eq!(value_of("9223372036854775807", &PLAIN), small(i64::MAX));
    assert_eq!(value_of("-9223372036854775808", &PLAIN), small(i64::MIN));
    assert_eq!(
        value_of("9223372036854775808", &PLAIN),
        big("9223372036854775808")
    );
    assert_eq!(
        value_of("-9223372036854775809", &PLAIN),
        big("-9223372036854775809")
    );
    assert_eq!(value_of("5.0", &PLAIN), Ok(Value::Float(5.0)));
    assert_eq!(
        value_of("1E2", &KEPT),
        Ok(Value::Decimal(100.0, "1E2".into()))
    );
    assert_eq!(value_of("2", &KEPT), small(2));
    // NaN and Infinity are no float's text
    assert_eq!(value_of("Infinity", &KEPT), Ok(Value::Float(f64::INFINITY)));
    assert!(matches!(value_of("NaN", &KEPT), Ok(Value::Float(x)) if x.is_nan()));
}

#[test]
fn a_refusal_says_its_kind_and_character() {
    assert_eq!(refused("", &PLAIN), Some((Kind::Syntax, 0)));
    assert_eq!(refused("\u{feff}1", &PLAIN), Some((Kind::Mark, 0)));
    assert_eq!(refused("[\"é€\",]", &PLAIN), Some((Kind::Syntax, 6)));
    assert_eq!(refused("01", &PLAIN), Some((Kind::Syntax, 1)));
    assert_eq!(refused("\"a", &PLAIN), Some((Kind::Syntax, 2)));
    let digits = "1".repeat(4301);
    assert_eq!(
        refused(&format!("[{digits}]"), &PLAIN),
        Some((Kind::LongInteger, 1))
    );
    // a float's text of 10,000 characters is read, and one over is not, where Python reads it
    let longest = format!("1.{}e5", "0".repeat(9996));
    assert_eq!(longest.len(), 10_000);
    assert_eq!(value_of(&longest, &PLAIN), Ok(Value::Float(100_000.0)));
    let longer = format!("1.{}e5", "0".repeat(9997));
    for options in [PLAIN, KEPT] {
        assert_eq!(refused(&longer, &options), Some((Kind::LongNumber, 0)));
    }
}

#[test]
fn nothing_shows_a_values_text() {
    let secret = "{\"name\":\"made up\",\"n\":123456789012345678901}";
    let got = read(secret, &PLAIN);
    assert!(got.is_ok());
    assert_eq!(format!("{got:?}"), "Ok(Read)");
    assert_eq!(format!("{:?}", got.map(|read| read.value)), "Ok(Value)");
    assert_eq!(format!("{:?}", Int::Big("123".into())), "Int");
    assert_eq!(
        read("[made up", &PLAIN).err().map(|e| e.to_string()),
        Some("JSON not read: Syntax at character 1".to_owned())
    );
}

#[test]
fn a_clone_is_the_same_value() {
    let text =
        r#"{"b":[null,true,-0.0,1E2,123456789012345678901,"x",[],{}],"a":{"d":1,"c":[2,3]}}"#;
    let value = value_of(text, &KEPT);
    assert!(value.is_ok());
    let value = value.unwrap_or(Value::Null);
    let copy = value.clone();
    assert!(copy == value);
    // the order of keys and each float's text, which `==` or `write` passes over
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    assert_eq!(write(&copy, style), write(&value, style));
    let (mut texts, mut copied) = (Vec::new(), Vec::new());
    decimals(&value, &mut texts);
    decimals(&copy, &mut copied);
    assert_eq!(texts, ["\"-0.0\"", "\"1E2\""]);
    assert_eq!(copied, texts);
}

/// Every kind of value `read` gives without `keep_decimals`, but NaN, which equals nothing
fn any_value() -> impl Strategy<Value = Value> {
    let leaf = prop_oneof![
        Just(Value::Null),
        any::<bool>().prop_map(Value::Bool),
        any::<i64>().prop_map(|n| Value::Int(Int::Small(n))),
        "-?[1-9][0-9]{19,40}".prop_map(|text| Value::Int(Int::Big(text.into()))),
        any::<f64>()
            .prop_filter("NaN", |x| !x.is_nan())
            .prop_map(Value::Float),
        prop_oneof![Just(f64::INFINITY), Just(-0.0)].prop_map(Value::Float),
        any::<String>().prop_map(Value::Str),
    ];
    leaf.prop_recursive(4, 40, 5, |inner| {
        prop_oneof![
            prop::collection::vec(inner.clone(), 0..5).prop_map(Value::Array),
            prop::collection::vec((any::<String>(), inner), 0..5)
                .prop_map(|pairs| Value::Object(pairs.into_iter().collect())),
        ]
    })
}

proptest! {
    #[test]
    fn what_is_written_reads_back(
        value in any_value(),
        ascii in any::<bool>(),
        sort_keys in any::<bool>(),
        compact in any::<bool>(),
    ) {
        let style = Style { ascii, sort_keys, compact };
        let text = write(&value, style);
        let back = read(&text, &PLAIN);
        prop_assert!(back.as_ref().is_ok_and(|read| !read.mended));
        let back = back.map(|read| read.value);
        prop_assert_eq!(back.as_ref(), Ok(&value));
        // the order of keys and the sign of zero, which `==` passes over
        prop_assert_eq!(back.map(|back| write(&back, style)), Ok(text));
    }

    #[test]
    fn nothing_panics(text in any::<String>(), built in "[\\[\\]{}\",:\\\\u0-9a-fdeEINn.+ -]{0,60}") {
        for text in [text, built] {
            if let Ok(read) = read(&text, &KEPT) {
                py_str(&read.value);
            }
        }
    }
}

#[test]
fn a_whole_number_as_a_float_is_python_s() {
    let float = |text: &str| match read(text, &PLAIN).map(|read| read.value) {
        Ok(Value::Int(n)) => n.to_f64(),
        _ => Some(f64::NAN),
    };
    assert_eq!(float("5"), Some(5.0));
    assert_eq!(float("-3"), Some(-3.0));
    // halfway goes to the even one
    assert_eq!(float("9007199254740993"), Some(9_007_199_254_740_992.0));
    assert_eq!(
        float("18446744073709551617"),
        Some(18_446_744_073_709_551_616.0)
    );
    assert_eq!(float(&"9".repeat(400)), None);
    assert_eq!(float(&format!("-{}", "9".repeat(400))), None);
}

#[test]
fn a_mended_value_says_where() {
    let held = |text: &str| {
        let read = read(text, &PLAIN);
        read.is_ok_and(|read| read.value.holds_replacement())
    };
    for text in [
        r#""a\ud800""#,
        r#"["b", ["\udc00"]]"#,
        r#"{"a\ud800": 1}"#,
        r#"{"a": {"b": ["\ud83d"]}}"#,
        "\"\u{fffd}\"",
    ] {
        assert!(held(text), "{text}");
    }
    for text in [r#""\ud83d\ude00""#, r#"["a", {"b": 1.5}]"#, "null", "5"] {
        assert!(!held(text), "{text}");
    }
}

/// `k0`, `k1`, ... up to `n` of them, each with its number. An object of few keys is held one way and of many another,
/// so the sizes go well past the change.
fn numbered(n: i64) -> Object {
    (0..n)
        .map(|i| (format!("k{i}"), Value::Int(Int::Small(i))))
        .collect()
}

const SIZES: [i64; 9] = [0, 1, 8, 31, 32, 33, 34, 65, 500];

fn keys_of(object: &Object) -> Vec<&str> {
    object.keys().map(AsRef::as_ref).collect()
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

#[test]
fn an_object_keeps_the_order_keys_were_first_put_in() {
    for n in SIZES {
        let mut object = numbered(n);
        let mut names: Vec<String> = (0..n).map(|i| format!("k{i}")).collect();
        assert_eq!(Ok(object.len()), usize::try_from(n));
        assert_eq!(object.is_empty(), n == 0);
        assert_eq!(keys_of(&object), names);
        assert!(object.values().cloned().eq((0..n).map(int)));
        assert!(
            object
                .iter()
                .rev()
                .map(|(key, _)| key.as_str())
                .eq(names.iter().rev().map(String::as_str))
        );
        for (i, name) in (0..n).zip(&names) {
            assert_eq!(object.get(name), Some(&int(i)));
            assert!(object.contains_key(name));
        }
        assert_eq!(object.get("none"), None);
        assert!(!object.contains_key("none"));
        assert_eq!(object.get_mut("none"), None);
        assert_eq!(object.remove("none"), None);

        // put again: the same place, the new value, and the old one given back
        if n > 0 {
            assert_eq!(object.insert("k0", int(-1)), Some(int(0)));
            assert_eq!(object.get("k0"), Some(&int(-1)));
        }
        assert_eq!(keys_of(&object), names);
        assert_eq!(object.insert("new".to_owned(), Value::Null), None);
        names.push("new".to_owned());
        assert_eq!(keys_of(&object), names);
        if let Some(value) = object.get_mut("new") {
            *value = int(7);
        }
        assert_eq!(object.get("new"), Some(&int(7)));

        // taken out: the rest keep their order
        let middle = names.remove(names.len() / 2);
        assert!(object.remove(&middle).is_some());
        assert!(!object.contains_key(&middle));
        assert_eq!(keys_of(&object), names);
        assert_eq!(object.len(), names.len());

        let mut changed = object.clone();
        changed.values_mut().for_each(|value| *value = Value::Null);
        assert_eq!(
            changed.values().filter(|v| **v == Value::Null).count(),
            names.len()
        );
        assert_eq!(keys_of(&changed), names);

        let owned: Vec<(Key, Value)> = object.clone().into_iter().collect();
        assert!(
            owned
                .iter()
                .map(|(key, _)| key.as_str())
                .eq(names.iter().map(String::as_str))
        );
        assert!(owned.iter().map(|(_, value)| value).eq(object.values()));
        let mut borrowed = 0;
        for (key, value) in &object {
            assert_eq!(object.get(key), Some(value));
            borrowed += 1;
        }
        assert_eq!(borrowed, names.len());
    }
}

#[test]
fn objects_are_equal_whatever_their_order() {
    for n in SIZES {
        let one = numbered(n);
        let turned: Object = (0..n).rev().map(|i| (format!("k{i}"), int(i))).collect();
        assert_eq!(Value::Object(one.clone()), Value::Object(turned.clone()));
        let mut other = turned.clone();
        other.insert("more", Value::Null);
        assert_ne!(one, other);
        assert_ne!(other, one);
        // as many keys, one of them another
        if n > 0 {
            other.remove("k0");
            assert_eq!(other.len(), one.len());
            assert_ne!(one, other);
            // the same keys, one value another
            let mut valued = turned;
            valued.insert("k0", Value::Null);
            assert_ne!(one, valued);
        }
    }
    // one that was large and is small again equals one that never was
    let mut shrunk = numbered(100);
    for i in 2..100 {
        shrunk.remove(&format!("k{i}"));
    }
    assert_eq!(shrunk, numbered(2));
    assert_eq!(numbered(2), shrunk);
}

#[test]
fn keys_put_twice_are_one_however_the_object_is_made() {
    for n in SIZES {
        let pairs = || {
            (0..n).chain(0..n).enumerate().map(|(at, i)| {
                (
                    format!("k{i}"),
                    Value::Bool(at < usize::try_from(n).unwrap_or(0)),
                )
            })
        };
        let collected: Object = pairs().collect();
        let mut extended = Object::new();
        extended.extend(pairs());
        let mut roomy = Object::with_capacity(1000);
        roomy.extend(pairs());
        for object in [collected, extended, roomy] {
            assert!(
                object
                    .keys()
                    .map(Key::as_str)
                    .eq(numbered(n).keys().map(Key::as_str))
            );
            assert!(object.values().all(|v| *v == Value::Bool(false)));
        }
    }
    let array = Object::from([("a", int(1)), ("b", int(2)), ("a", int(3))]);
    assert_eq!(keys_of(&array), ["a", "b"]);
    assert_eq!(array.get("a"), Some(&int(3)));
    assert_eq!(Object::default(), Object::new());
}

#[test]
fn a_large_object_is_read_and_written_as_a_small_one_is() {
    // each key twice, the second time the other way round
    let first = (0..100).map(|i| format!("\"k{i}\":{i}"));
    let again = (0..100).rev().map(|i| format!("\"k{i}\":{}", i + 1));
    let text = format!("{{{}}}", first.chain(again).collect::<Vec<_>>().join(","));
    let got = read(&text, &PLAIN);
    assert!(got.as_ref().is_ok_and(|read| read.repeated));
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    let expected: Vec<String> = (0..100).map(|i| format!("\"k{i}\":{}", i + 1)).collect();
    assert_eq!(
        got.as_ref().map(|read| write(&read.value, style)),
        Ok(format!("{{{}}}", expected.join(",")))
    );
    let mut sorted = expected;
    // by the key, which is what is before the colon's quote
    sorted.sort_by_key(|entry| entry.split("\":").next().map(str::to_owned));
    let by_key = Style {
        sort_keys: true,
        ..style
    };
    assert_eq!(
        got.map(|read| write(&read.value, by_key)),
        Ok(format!("{{{}}}", sorted.join(",")))
    );
}

#[test]
fn a_key_is_its_text_however_it_is_held() {
    let fixed = Key::from("name");
    let owned = Key::from("name".to_owned());
    assert!(fixed == owned);
    assert!(fixed != Key::from("Name"));
    assert_eq!(fixed.as_str(), "name");
    assert_eq!(owned.as_ref(), "name");
    assert_eq!(&*owned.clone(), "name");
    let set: std::collections::HashSet<Key> = [fixed, owned].into_iter().collect();
    assert_eq!(set.len(), 1);
}

#[test]
fn a_key_and_an_object_show_nothing_of_their_text() {
    let object = Object::from([("made up", Value::Str("made up".to_owned()))]);
    assert_eq!(format!("{object:?}"), "Object");
    assert_eq!(format!("{:?}", object.keys().next()), "Some(Key)");
}

#[cfg(target_pointer_width = "64")]
#[test]
fn a_value_is_small() {
    assert_eq!(size_of::<Value>(), 32);
    assert_eq!(size_of::<Object>(), 24);
    assert_eq!(size_of::<Key>(), 24);
}

#[test]
fn deep_large_objects_are_safe() {
    let small = std::thread::Builder::new().stack_size(512 * 1024);
    let done = small.spawn(|| {
        // 512 objects inside each other, each with more keys than are searched one by one
        let before: String = (0..40).map(|i| format!("\"k{i}\":0,")).collect();
        let text = deep(&format!("{{{before}\"a\":"), "1", "}", 512);
        let value = value_of(&text, &PLAIN);
        assert!(value.is_ok());
        let value = value.unwrap_or(Value::Null);
        let style = Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        };
        assert_eq!(write(&value, style), text);
        assert!(!py_str(&value).is_empty());
        let copy = value.clone();
        assert!(copy == value);
        drop(value);
        drop(copy);
    });
    assert!(done.is_ok_and(|thread| thread.join().is_ok()));
}

/// The least of a few times `work` takes
fn least(work: impl Fn()) -> Duration {
    (0..3)
        .map(|_| {
            let start = Instant::now();
            work();
            start.elapsed()
        })
        .min()
        .unwrap_or_default()
}

/// Ten times the input must take about ten times the time, and a busy machine a few times that: square time would take a
/// hundred times it
fn in_proportion(text: impl Fn(usize) -> String, keys: impl Fn(usize) -> usize) {
    let time = |n| {
        let text = text(n);
        least(|| {
            let value = value_of(&text, &PLAIN);
            assert!(matches!(&value, Ok(Value::Object(map)) if map.len() == keys(n)));
            // looking every key up, and comparing, stay in proportion too
            if let Ok(Value::Object(map)) = &value {
                assert!(map.keys().all(|key| map.contains_key(key)));
            }
            assert!(value.clone() == value);
        })
    };
    let (tenth, whole) = (time(20_000), time(200_000));
    assert!(
        whole < tenth * 40,
        "{tenth:?} for a tenth, {whole:?} for all"
    );
}

#[test]
fn many_keys_are_read_in_proportion_to_their_number() {
    let text = |n: usize| {
        let entries: Vec<String> = (0..n).map(|i| format!("\"k{i}\":1")).collect();
        format!("{{{}}}", entries.join(","))
    };
    in_proportion(text, |n| n);
}

#[test]
fn a_key_repeated_many_times_is_read_in_proportion_to_their_number() {
    in_proportion(|n| format!("{{{}}}", vec!["\"a\":1"; n].join(",")), |_| 1);
}

#[test]
fn an_object_s_entries_say_how_many_are_left() {
    for n in [0, 5, 100] {
        let object = numbered(n);
        let mut left = usize::try_from(n).unwrap_or(0);
        let mut borrowed = object.iter();
        let mut owned = object.clone().into_iter();
        loop {
            assert_eq!(borrowed.size_hint(), (left, Some(left)));
            assert_eq!(borrowed.len(), left);
            assert_eq!(owned.size_hint(), (left, Some(left)));
            assert_eq!(owned.len(), left);
            if left == 0 {
                break;
            }
            left -= 1;
            assert!(owned.next().is_some());
            // from each end in turn
            let taken = if left.is_multiple_of(2) {
                borrowed.next()
            } else {
                borrowed.next_back()
            };
            assert!(taken.is_some());
        }
    }
}

/// As many keys in all, in objects of 3,000 and of 30: looking each one up takes about as long, as objects of many keys
/// have an index. Searched one by one, those of 3,000 would take some hundred times as long, so that a busy machine,
/// which can make one of the two several times slower, is told from a missing index.
#[test]
fn keys_of_large_objects_are_found_as_fast_as_those_of_small_ones() {
    // of one length and alike up to the end, so that telling two apart takes reading both
    let start = "k".repeat(100);
    let time = |keys: usize| {
        let names: Vec<String> = (0..keys).map(|i| format!("{start}{i:04}")).collect();
        let objects: Vec<Object> = (0..30_000 / keys)
            .map(|_| names.iter().map(|k| (k.clone(), Value::Null)).collect())
            .collect();
        least(|| {
            for object in &objects {
                assert!(names.iter().all(|name| object.contains_key(name)));
            }
        })
    };
    let (small, large) = (time(30), time(3000));
    assert!(
        large < small * 10,
        "{small:?} in objects of 30, {large:?} of 3,000"
    );
}

#[test]
fn read_with_nothing_more_reads_as_read_does() {
    for cells in rows(READ, READ_ROWS) {
        let text = string(cells.first().copied().unwrap_or_default());
        for options in [&PLAIN, &KEPT] {
            let mut charge = |_| true;
            let more = More {
                charge: Some(&mut charge),
                ..More::default()
            };
            let plain = read(&text, options).map_err(ReadError::Json);
            // a NaN is equal to nothing, so what they hold is compared as it is written
            let shown = |read: Result<pycompat::json::Read, ReadError>| {
                read.map(|read| {
                    (
                        py_str(&read.value),
                        read.mended,
                        read.repeated,
                        read.left_out,
                    )
                })
            };
            assert_eq!(
                shown(read_with(&text, options, more)),
                shown(plain),
                "{text}"
            );
        }
    }
}

#[test]
fn numbers_no_browser_reads_are_left_out_when_asked() {
    let more = || More {
        non_finite: NonFinite::LeaveOut,
        charge: None,
    };
    let long = "1".repeat(5000);
    let text = format!(r#"{{"a":NaN,"a":[-Infinity, 1e999, {long}, 2]}}"#);
    let read = read_with(&text, &PLAIN, more()).ok();
    assert_eq!(read.as_ref().map(|read| read.left_out), Some(4));
    assert_eq!(
        read.map(|read| py_str(&read.value)),
        Some("{'a': [None, None, None, 2]}".to_owned())
    );
}

#[test]
fn a_charge_that_says_no_more_stops_the_read() {
    for text in ["[1, 2]", "\"a\"", "{\"a\": {}}", "123456789012345678901"] {
        let mut charge = |_| false;
        let more = More {
            charge: Some(&mut charge),
            ..More::default()
        };
        assert_eq!(
            read_with(text, &PLAIN, more).err(),
            Some(ReadError::Refused),
            "{text}"
        );
    }
}

#[test]
fn what_is_charged_covers_what_is_kept() {
    let items = 10_000;
    let text = format!(
        "[{}]",
        vec!["{\"key\": \"a text of some length\"}"; items].join(",")
    );
    let mut charged = 0;
    let mut charge = |bytes: usize| {
        charged += bytes;
        true
    };
    let more = More {
        charge: Some(&mut charge),
        ..More::default()
    };
    assert!(read_with(&text, &PLAIN, more).is_ok());
    // each item: its place, the object's one entry, the key and the text
    let kept = items * (size_of::<Value>() + size_of::<(Key, Value)>() + 3 + 21);
    assert!((kept..4 * kept).contains(&charged), "{charged} for {kept}");
}

#[test]
fn a_decimals_own_text_is_charged() {
    let items = 1_000;
    let text = format!(
        "[{}]",
        vec![format!("1.{}", "0".repeat(100)); items].join(",")
    );
    let mut charged = 0;
    let mut charge = |bytes: usize| {
        charged += bytes;
        true
    };
    let more = More {
        charge: Some(&mut charge),
        ..More::default()
    };
    assert!(read_with(&text, &KEPT, more).is_ok());
    let kept = items * (size_of::<Value>() + 102);
    assert!(charged >= kept, "{charged} for {kept}");
}
