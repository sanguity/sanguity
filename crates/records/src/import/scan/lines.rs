//! The words text recognition found on a page, where each is, and the lines they make (0.4.2's `ocr_lines`)

use std::fmt;

use pycompat::number::{parse_float, round_to};
use pycompat::text::{Major, decimal, major};

/// More words than a page of lab results has: the page is not read
pub const MAX_WORDS: usize = 20_000;
/// A word's text is cut to this many characters
pub const WORD_CHARS: usize = 200;
/// A gap or an indent of a line is at most this many spaces: the places are anyone's, the text can't be huge
pub const MAX_SPACES: usize = 200;
/// About 3 degrees: a page turned more than this is taken as it is
const SLOPE_MAX: f64 = 0.05;

/// Where a word or a line is on the page: left, top, width and height in pixels
pub type Boxed = [u32; 4];

/// A word's place in its line's text, in characters, and on the page
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Placed {
    pub at: (usize, usize),
    pub conf: u8,
    pub r#box: Boxed,
}

/// One line of a page: its words with one space for each character of gap between them
#[derive(Clone, PartialEq, Eq)]
pub struct Line {
    pub text: String,
    pub r#box: Boxed,
    /// The least sure of its words
    pub conf: u8,
    pub words: Vec<Placed>,
}

/// Its text is a record's: none of it shows
impl fmt::Debug for Line {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Line")
    }
}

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

/// The middle value, or the mean of the two middle ones; `values` isn't empty
fn median(mut values: Vec<f64>) -> f64 {
    values.sort_by(f64::total_cmp);
    let half = values.len() / 2;
    let upper = values.get(half).copied().unwrap_or_default();
    if values.len() % 2 == 1 {
        return upper;
    }
    let lower = half.checked_sub(1).and_then(|at| values.get(at));
    lower.map_or(upper, |lower| (lower + upper) / 2.0)
}

/// A word with its middle's height, and its place on the page turned straight
#[derive(Clone, Copy)]
struct At<'a> {
    word: &'a Word,
    middle: f64,
    x: f64,
    y: f64,
}

/// The items in the order of their key, a new row where the gap to the one before is over half the usual height
fn rows<'a>(mut items: Vec<At<'a>>, key: fn(&At) -> f64, height: f64) -> Vec<Vec<At<'a>>> {
    items.sort_by(|a, b| key(a).total_cmp(&key(b)));
    let mut rows: Vec<Vec<At>> = Vec::new();
    let mut last = None;
    for item in items {
        let at = key(&item);
        if last.is_none_or(|last| at - last > height / 2.0) {
            rows.push(Vec::new());
        }
        if let Some(row) = rows.last_mut() {
            row.push(item);
        }
        last = Some(at);
    }
    rows
}

/// The spaces a gap of `pixels` is, each `width` wide
fn spaces(pixels: f64, width: f64, least: usize) -> usize {
    let count = (pixels / width).round_ties_even();
    // within 0 to MAX_SPACES, which a usize holds
    (count.max(0.0).min(MAX_SPACES as f64) as usize).max(least)
}

/// Words as lines, top to bottom, a page that was scanned or photographed a little turned made straight. No character
/// of a word is changed.
pub fn lines(words: &[Word]) -> Vec<Line> {
    if words.is_empty() {
        return Vec::new();
    }
    let height = median(words.iter().map(|w| f64::from(w.height)).collect()).max(1.0);
    let widths = words.iter().map(|w| {
        let chars = w.text.chars().count().max(1);
        f64::from(w.width) / chars as f64
    });
    let width = median(widths.collect()).max(1.0);
    let all: Vec<At> = words
        .iter()
        .map(|word| At {
            word,
            middle: f64::from(word.top) + f64::from(word.height) / 2.0,
            x: 0.0,
            y: 0.0,
        })
        .collect();
    let mut slopes = Vec::new();
    for mut row in rows(all.clone(), |w| w.middle, height) {
        row.sort_by_key(|w| w.word.left);
        for pair in row.windows(2) {
            let [a, b] = pair else { continue };
            if b.word.left > a.word.left {
                let across = f64::from(b.word.left) - f64::from(a.word.left);
                slopes.push((b.middle - a.middle) / across);
            }
        }
    }
    let mut slope = if slopes.is_empty() {
        0.0
    } else {
        median(slopes)
    };
    if slope.abs() > SLOPE_MAX {
        slope = 0.0;
    }
    let turned: Vec<At> = all
        .into_iter()
        .map(|w| At {
            x: f64::from(w.word.left) + w.middle * slope,
            y: w.middle - f64::from(w.word.left) * slope,
            ..w
        })
        .collect();
    let edge = turned.iter().map(|w| w.x).fold(f64::INFINITY, f64::min);
    let mut out = Vec::new();
    for mut row in rows(turned, |w| w.y, height) {
        row.sort_by(|a, b| a.x.total_cmp(&b.x));
        out.push(line(&row, edge, width));
    }
    out
}

/// The words of one row, in order, as a line
fn line(row: &[At], edge: f64, width: f64) -> Line {
    let mut text = String::new();
    let mut length = 0;
    let mut words = Vec::with_capacity(row.len());
    let mut before: Option<&At> = None;
    let (mut left, mut top, mut right, mut bottom) = (u32::MAX, u32::MAX, 0, 0);
    let mut conf = u8::MAX;
    for at in row {
        let gap = match before {
            None => spaces(at.x - edge, width, 0),
            Some(a) => spaces(at.x - (a.x + f64::from(a.word.width)), width, 1),
        };
        text.extend(std::iter::repeat_n(' ', gap));
        length += gap;
        let w = at.word;
        let chars = w.text.chars().count();
        text.push_str(&w.text);
        words.push(Placed {
            at: (length, length + chars),
            conf: w.conf,
            r#box: [w.left, w.top, w.width, w.height],
        });
        length += chars;
        left = left.min(w.left);
        top = top.min(w.top);
        right = right.max(w.left.saturating_add(w.width));
        bottom = bottom.max(w.top.saturating_add(w.height));
        conf = conf.min(w.conf);
        before = Some(at);
    }
    Line {
        text,
        r#box: [
            left,
            top,
            right.saturating_sub(left),
            bottom.saturating_sub(top),
        ],
        conf,
        words,
    }
}
