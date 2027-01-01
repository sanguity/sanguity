//! HTML as text and bytes as text, against the tables Python wrote (`python3 tools/pycompat_data.py html_entities`,
//! `text_decode`; each module says its table's cells).

use std::time::{Duration, Instant};

use proptest::prelude::*;
use records::read::html::{strip, unescape};
use records::read::text::{TextError, decode};

const HTML: &str = include_str!("data/html_entities.tsv");
const HTML_ROWS: usize = 3616;
const DECODE: &str = include_str!("data/text_decode.tsv");
const DECODE_ROWS: usize = 1400;

/// A JSON string's text
fn string(cell: &str) -> String {
    let options = pycompat::json::Options {
        max_depth: 1,
        keep_decimals: false,
    };
    let read = pycompat::json::read(cell, &options);
    let text = read.ok().and_then(|read| match read.value {
        pycompat::json::Value::Str(text) => Some(text),
        _ => None,
    });
    assert!(text.is_some(), "a cell isn't a JSON string");
    text.unwrap_or_default()
}

/// The rows of one function of the HTML table that `said` gives otherwise
fn differing(function: &str, said: fn(&str) -> String) -> Vec<&'static str> {
    assert_eq!(HTML.lines().count(), HTML_ROWS);
    HTML.lines()
        .filter(|row| {
            let cells: Vec<&str> = row.split('\t').collect();
            let [name, text, gave] = cells.as_slice() else {
                return true;
            };
            // a lone surrogate, which no Rust text holds, is in no row
            *name == function && said(&string(text)) != string(gave)
        })
        .take(5)
        .collect()
}

#[test]
fn unescape_matches() {
    assert_eq!(differing("unescape", unescape), Vec::<&str>::new());
    assert_eq!(unescape("&#x80;"), "\u{20ac}");
    assert_eq!(unescape("&notit;"), "\u{ac}it;");
    assert_eq!(unescape("&#0;"), "\u{fffd}");
    assert_eq!(unescape("a &lt; b &amp; c"), "a < b & c");
    // Python refuses to convert a number of over 4,300 digits; it is past the last character, as any such number is
    assert_eq!(unescape(&format!("&#{};", "9".repeat(5000))), "\u{fffd}");
    assert_eq!(unescape(&format!("&#{}65;", "0".repeat(5000))), "A");
}

#[test]
fn strip_html_matches() {
    assert_eq!(differing("strip", strip), Vec::<&str>::new());
    assert_eq!(strip("<p>a&nbsp;b</p>"), " a b ");
}

#[test]
fn long_tags_are_linear() {
    let start = Instant::now();
    let many = "<".repeat(1 << 20);
    assert_eq!(strip(&many), many);
    let open = format!("<{}", "a".repeat(1 << 20));
    assert_eq!(strip(&open), open);
    let refs = "&".repeat(1 << 20);
    assert_eq!(unescape(&refs), refs);
    let near = "&abcdefghijklmnopqrstuvwxyzabcdef".repeat(1 << 15);
    assert_eq!(unescape(&near), near);
    assert!(start.elapsed() < Duration::from_secs(2));
}

#[test]
fn decode_matches() {
    assert_eq!(DECODE.lines().count(), DECODE_ROWS);
    let differ: Vec<&str> = DECODE
        .lines()
        .filter(|row| {
            let cells: Vec<&str> = row.split('\t').collect();
            let [hex, declared, gave] = cells.as_slice() else {
                return true;
            };
            let raw: Option<Vec<u8>> = (0..hex.len())
                .step_by(2)
                .map(|at| u8::from_str_radix(hex.get(at..at + 2)?, 16).ok())
                .collect();
            let declared = (!declared.is_empty()).then_some(*declared);
            raw.is_none_or(|raw| decode(&raw, declared) != Ok(string(gave)))
        })
        .take(5)
        .collect();
    assert_eq!(differ, Vec::<&str>::new());
}

#[test]
fn an_encoding_not_read_here_is_said() {
    assert_eq!(
        decode(b"a", Some("shift_jis")),
        Err(TextError::UnknownEncoding)
    );
}

proptest! {
    #[test]
    fn any_text_no_panic(text in "(&#?x?|<|>|[a-z0-9;é ]){0,40}") {
        prop_assert!(unescape(&text).len() <= text.len() * 3);
        prop_assert!(strip(&text).len() <= text.len() * 3);
    }

    #[test]
    fn any_bytes_no_panic(raw in proptest::collection::vec(any::<u8>(), 0..60)) {
        for declared in [None, Some("utf-8"), Some("utf-16"), Some("cp1252"), Some("latin-1")] {
            prop_assert!(decode(&raw, declared).is_ok());
        }
    }
}
