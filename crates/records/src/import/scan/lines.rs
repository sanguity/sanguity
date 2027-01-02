//! The words text recognition found on a page, and where each is

use std::fmt;

use pycompat::number::{parse_float, round_to};
use pycompat::text::{Major, decimal, major};

/// More words than a page of lab results has: the page is not read
pub const MAX_WORDS: usize = 20_000;
/// A word's text is cut to this many characters
pub const WORD_CHARS: usize = 200;

/// One word Tesseract read, and where it is on the page, in pixels
#[derive(Clone, PartialEq, Eq)]
pub struct Word {
    pub text: String,
    pub left: u32,
    pub top: u32,
    pub width: u32,
    pub height: u32,
    /// How sure Tesseract is of it, 0 to 100
    pub conf: u8,
}

/// Its text is a record's: none of it shows
impl fmt::Debug for Word {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Word")
    }
}

/// The words of a page and where they are, in Tesseract's order
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Words(pub Vec<Word>);

impl fmt::Debug for Words {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Words({})", self.0.len())
    }
}

/// 1 to 6 digits of any script, as Python's `\d{1,6}` and `int` take them
fn number(text: &str) -> Option<u32> {
    let mut value = 0;
    let mut digits = 0;
    for c in text.chars() {
        digits += 1;
        if digits > 6 {
            return None;
        }
        value = value * 10 + u32::from(decimal(c)?);
    }
    (digits > 0).then_some(value)
}

/// The word of one row of Tesseract's TSV, where it is a whole word's row of the exact shape
fn word(row: &str) -> Option<Word> {
    let mut cells = row.split('\t');
    if cells.next()? != "5" {
        return None;
    }
    // the page, block, paragraph, line and word numbers are not looked at
    let mut cells = cells.skip(5);
    let mut next = || cells.next();
    let [left, top, width, height] = [next()?, next()?, next()?, next()?].map(number);
    let (conf, text) = (next()?, next()?);
    if next().is_some() {
        return None;
    }
    let (width, height) = (width?, height?);
    if width < 1 || height < 1 {
        return None;
    }
    let conf = parse_float(conf).filter(|conf| (0.0..=100.0).contains(conf))?;
    let text: String = text
        .chars()
        .filter(|&c| !matches!(major(c), Major::C | Major::Z))
        .take(WORD_CHARS)
        .collect();
    (!text.is_empty()).then_some(Word {
        text,
        left: left?,
        top: top?,
        width,
        height,
        // within 0 to 100, which a u8 holds
        conf: round_to(conf, 0) as u8,
    })
}

/// Tesseract's TSV as words; None over [`MAX_WORDS`]
pub fn words(tsv: &str) -> Option<Vec<Word>> {
    let mut words = Vec::new();
    // a row ends at a newline alone: a word may hold any other line end
    for word in tsv.split('\n').filter_map(word) {
        if words.len() >= MAX_WORDS {
            return None;
        }
        words.push(word);
    }
    Some(words)
}

impl Words {
    /// Tesseract's answer, as it came, as words; None over [`MAX_WORDS`]
    pub fn of(answer: &[u8]) -> Option<Words> {
        words(&String::from_utf8_lossy(answer)).map(Words)
    }
}
