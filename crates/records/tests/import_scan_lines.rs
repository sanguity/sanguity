//! The words of a scanned page and the lines they make: those are 0.4.2's (the table ocr_lines), and no text of either
//! shows in a `Debug`. Made-up data only.

use pycompat::json::{self, Options, Value};
use records::import::scan::lines::{
    Line, MAX_SPACES, MAX_WORDS, Placed, WORD_CHARS, Word, Words, lines, words,
};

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

fn numbers<const N: usize>(value: &Value) -> Option<[u32; N]> {
    let Value::Array(items) = value else {
        return None;
    };
    let all: Option<Vec<u32>> = items
        .iter()
        .map(|n| json::py_str(n).parse().ok()) // weakened: a line short of one fails below
        .collect();
    all?.try_into().ok() // weakened: as above
}

fn number(value: &Value) -> Option<u32> {
    json::py_str(value).parse().ok() // weakened: as above
}

/// A line as 0.4.2 writes one
fn row(line: &Value) -> Option<Line> {
    let Value::Object(line) = line else {
        return None;
    };
    let Value::Array(held) = line.get("words")? else {
        return None;
    };
    let placed = |word: &Value| {
        let Value::Object(word) = word else {
            return None;
        };
        let [start, end] = numbers::<2>(word.get("at")?)?;
        Some(Placed {
            at: (start as usize, end as usize),
            conf: u8::try_from(number(word.get("conf")?)?).ok()?, // weakened: as above
            r#box: numbers(word.get("box")?)?,
        })
    };
    Some(Line {
        text: json::py_str(line.get("text")?),
        r#box: numbers(line.get("box")?)?,
        conf: u8::try_from(number(line.get("conf")?)?).ok()?, // weakened: as above
        words: held.iter().map(placed).collect::<Option<_>>()?,
    })
}

/// Every row of the table, and no other kind of row, is held to one of the two functions
#[test]
fn the_lines_of_words_are_0_4_2_s() {
    let mut rows = 0;
    for line in OCR_LINES.lines() {
        let cells: Vec<&str> = line.split('\t').collect();
        let &[name, given, held] = cells.as_slice() else {
            panic!("{line}");
        };
        if name == "words" {
            continue;
        }
        assert_eq!(name, "lines", "{line}");
        rows += 1;
        let (Value::Array(given), Value::Array(held)) = (value(given), value(held)) else {
            panic!("{line}");
        };
        let given: Option<Vec<Word>> = given.iter().map(said).collect();
        let expected: Option<Vec<Line>> = held.iter().map(row).collect();
        assert_eq!(lines(&given.unwrap()), expected.unwrap(), "{line}");
    }
    assert!(rows > 60, "{rows}");
}

fn word(text: &str, left: u32, top: u32) -> Word {
    Word {
        text: text.to_owned(),
        left,
        top,
        width: 10,
        height: 12,
        conf: 96,
    }
}

#[test]
fn a_gap_is_at_most_200_spaces() {
    let got = lines(&[
        word("a", 0, 0),
        word("b", 999_999, 0),
        word("c", 999_999, 100),
    ]);
    let lengths: Vec<usize> = got.iter().map(|line| line.text.len()).collect();
    assert_eq!(lengths, [MAX_SPACES + 2, MAX_SPACES + 1]);
    assert_eq!(MAX_SPACES, 200);
}

#[test]
fn a_page_of_the_most_words_makes_its_lines() {
    // half on one row, half a row each: neither way is gone over once for each word again
    let page: Vec<Word> = (0..10_000)
        .map(|i| word("a", i * 11, 0))
        .chain((0..10_000).map(|i| word("b", 0, 100 + i * 30)))
        .collect();
    assert_eq!(page.len(), MAX_WORDS);
    let got = lines(&page);
    assert_eq!(got.len(), 10_001);
    assert_eq!(got.iter().map(|l| l.words.len()).sum::<usize>(), MAX_WORDS);
}

/// A page whose words have no height still takes one pixel as the height of a row
#[test]
fn words_of_no_height_share_a_row_half_a_pixel_apart() {
    let flat = |text: &str, left, top, height| Word {
        height,
        ..word(text, left, top)
    };
    let got = lines(&[
        flat("a", 0, 0, 0),
        flat("b", 100, 0, 1),
        flat("c", 0, 100, 0),
    ]);
    let counts: Vec<usize> = got.iter().map(|line| line.words.len()).collect();
    assert_eq!(counts, [2, 1]);
}

#[test]
fn a_debug_of_a_line_shows_no_text() {
    let got = lines(&[word("zinnwaldite", 0, 0)]);
    assert_eq!(format!("{got:?}"), "[Line]");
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
