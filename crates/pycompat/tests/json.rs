//! JSON and `str()` against the tables Python wrote (`python3 tools/pycompat_data.py json_read`, `json_write`,
//! `py_str`; each tool's module says its table's cells).

use indexmap::IndexMap;
use proptest::prelude::*;
use pycompat::json::{Int, JsonError, Kind, Options, Style, Value, py_str, read, write};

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
    let one = IndexMap::from([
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
