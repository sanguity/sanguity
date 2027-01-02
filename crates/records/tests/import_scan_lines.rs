//! The words of a scanned page: those of Tesseract's TSV are 0.4.2's (the table ocr_lines), and no word's text shows in
//! a `Debug`. Made-up data only.

use pycompat::json::{self, Options, Value};
use records::import::scan::lines::{MAX_WORDS, WORD_CHARS, Word, Words, words};

const OCR_LINES: &str = include_str!("data/ocr_lines.tsv");

fn value(cell: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(cell, &options).map_or(Value::Bool(false), |read| read.value)
}

/// A word as 0.4.2 writes one
fn said(word: &Value) -> Option<Word> {
    let Value::Object(word) = word else {
        return None;
    };
    let number = |name: &str| json::py_str(word.get(name)?).parse::<u32>().ok(); // weakened: a word short of one fails below
    Some(Word {
        text: json::py_str(word.get("text")?),
        left: number("left")?,
        top: number("top")?,
        width: number("width")?,
        height: number("height")?,
        conf: u8::try_from(number("conf")?).ok()?, // weakened: as above
    })
}

#[test]
fn the_words_of_a_tsv_are_0_4_2_s() {
    let mut rows = 0;
    for line in OCR_LINES.lines() {
        let mut cells = line.split('\t');
        if cells.next() != Some("words") {
            continue;
        }
        rows += 1;
        let (Value::Str(tsv), Value::Array(held)) =
            (value(cells.next().unwrap()), value(cells.next().unwrap()))
        else {
            panic!("{line}");
        };
        let expected: Option<Vec<Word>> = held.iter().map(said).collect();
        let expected = expected.unwrap();
        assert_eq!(words(&tsv), Some(expected.clone()), "{line}");
        assert_eq!(Words::of(tsv.as_bytes()), Some(Words(expected)), "{line}");
    }
    assert!(rows > 80, "{rows}");
}

#[test]
fn more_words_than_a_page_has_are_none() {
    let row = "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t96\ta\n";
    assert_eq!(words(&row.repeat(MAX_WORDS)).unwrap().len(), MAX_WORDS);
    assert_eq!(words(&row.repeat(MAX_WORDS + 1)), None);
    assert_eq!((MAX_WORDS, WORD_CHARS), (20_000, 200));
}

#[test]
fn a_debug_counts_words_and_shows_no_text() {
    let row = "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t96\tzinnwaldite\n";
    let read = Words::of(row.repeat(3).as_bytes()).unwrap();
    assert_eq!(format!("{read:?}"), "Words(3)");
    assert_eq!(format!("{:?}", read.0), "[Word, Word, Word]");
}
