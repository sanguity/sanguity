//! A scan's pages of words, and the results read from them (0.4.2's `scan_read`, and the shapes `_scan_ok` holds)
//!
//! What goes in ([`Ask::scan`](crate::import::Ask::scan)) is what text recognition made of a document: {"pages":
//! [{"source", "lines", "marks", "none"}], "count", "capped", "minutes"}. What comes out
//! ([`Read::scan`](crate::import::Read::scan)) is what was read of it: {"rows", "unread", "report"}.
//!
//! On a recognised page stray marks are read past and a flag run into its value is set apart. No character of what was
//! read is changed, each doubt about a result is said with it, and each line of a table that isn't read is listed.

use std::borrow::Cow;
use std::collections::HashMap;
use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Int, Key, Object, Value};
use pycompat::text::{decimal, is_space, strip};

use crate::import::ccda::heap;
use crate::import::clinical::value_number_of;
use crate::import::pdf_labs::Layout;
use crate::import::pdf_labs::importer::{knowing, layouts};
use crate::import::pdf_labs::layout::{at_start, cells, is_number, search, whole};
use crate::import::pdf_labs::report::{self, Found, Listed, Mark, Place, Report, mended, work};
use crate::import::{Budget, Stop};
use crate::labs::names::LabNames;
use crate::labs::number::{DecimalComma, bound_at, comparator, numbers, spaces};
use crate::labs::ranges::{Bounds, Edge, flag_word, range_flag, range_part, range_text, way};
use crate::labs::row::block;

/// Rows, and lines not read, of one document's scan
pub const MAX_ITEMS: usize = 5_000;
/// A result's cell longer than this is no row: its line is listed as not read
pub const CELL_CHARS: usize = 200;
/// The characters of a line not read that are kept
const LINE_CHARS: usize = 2_000;
/// A line's words, stray marks apart, less sure than this are marked
const UNSURE_BELOW: f64 = 80.0;
/// The marks a recognised page may carry between words
const STRAY: &str = ".,:;'\"`|!_~‘’“”·•«»©";
/// Those that may be stuck to a word's edge
const EDGE: &str = ":;‘'|.";
const CODES: [&str; 7] = [
    "unsure", "tenfold", "decimals", "flag", "norange", "glued", "stray",
];
const WHY: [&str; 7] = [
    "not_result",
    "not_number",
    "no_table",
    "panel_digits",
    "panel_empty",
    "undated",
    "outside_table",
];

/// A scan's words going in, or its rows coming out: a value of one of the shapes said above. Which of the two is
/// said where one is taken in.
#[derive(Clone, PartialEq)]
pub struct Scan(Value);

impl Scan {
    /// The words of a scan's pages as they are handed to a reading, where the value has their shape
    pub fn words(value: &Value) -> Option<Scan> {
        words_shaped(value).then(|| Scan(value.clone()))
    }

    /// What was read of a scan as it is handed back, where the value has its shape and is no larger than a review takes
    pub fn rows(value: &Value) -> Option<Scan> {
        rows_shaped(value).then(|| Scan(value.clone()))
    }

    /// A scan made here
    pub(super) fn made(value: Value) -> Scan {
        Scan(value)
    }

    /// Whether this is what was read of a scan, in its shape and no larger than a review takes
    pub fn listed(&self) -> bool {
        rows_shaped(&self.0)
    }

    pub fn value(&self) -> &Value {
        &self.0
    }
}

impl fmt::Debug for Scan {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Scan")
    }
}

// ---------------------------------------------------------------- the shapes

pub(super) fn text_of(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

pub(super) fn list_of(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn words_shaped(value: &Value) -> bool {
    let Value::Object(scan) = value else {
        return false;
    };
    let only = |of: &Object, keys: &[&str]| of.iter().all(|(k, _)| keys.contains(&k.as_str()));
    let or_null = |name: &str, int: bool| match scan.get(name) {
        None | Some(Value::Null) => true,
        Some(Value::Int(_)) => int,
        Some(Value::Str(_)) => !int,
        Some(_) => false,
    };
    let page = |page: &Value| {
        let Value::Object(page) = page else {
            return false;
        };
        let word = |name| matches!(page.get(name), None | Some(Value::Null | Value::Str(_)));
        let lines = page.get("lines").and_then(list_of);
        only(page, &["source", "lines", "marks", "none"])
            && word("source")
            && word("none")
            && lines.is_some_and(|lines| lines.iter().all(|l| matches!(l, Value::Str(_))))
    };
    only(scan, &["pages", "count", "capped", "minutes"])
        && or_null("count", true)
        && or_null("minutes", true)
        && or_null("capped", false)
        && scan
            .get("pages")
            .and_then(list_of)
            .is_some_and(|pages| pages.iter().all(page))
}

/// The value is an object of exactly these keys
fn exactly<'a>(v: &'a Value, keys: &[&str]) -> Option<impl Fn(&str) -> &'a Value> {
    let Value::Object(o) = v else { return None };
    (o.len() == keys.len() && keys.iter().all(|k| o.contains_key(k)))
        .then_some(move |name: &str| o.get(name).unwrap_or(&Value::Null))
}

fn within(v: &Value, most: usize) -> bool {
    text_of(v).is_some_and(|s| s.chars().nth(most).is_none())
}

/// A code of `codes` with its words
fn said(v: &Value, codes: &[&str]) -> bool {
    exactly(v, &["code", "words"]).is_some_and(|of| {
        text_of(of("code")).is_some_and(|c| codes.contains(&c)) && within(of("words"), 300)
    })
}

fn whole_number(v: &Value) -> bool {
    matches!(v, Value::Int(_))
}

/// A time as a report's is written, on a real day
fn is_time(v: &Value) -> bool {
    let Some(t) = text_of(v) else { return false };
    let shape: &[u8] = match t.len() {
        19 => b"dddd-dd-ddTdd:dd:dd",
        25 => b"dddd-dd-ddTdd:dd:dd+dd:dd",
        _ => return false,
    };
    let fits = t.bytes().zip(shape).all(|(c, &of)| match of {
        b'd' => c.is_ascii_digit(),
        b'+' => c == b'+' || c == b'-',
        of => c == of,
    });
    if !fits {
        return false;
    }
    let two = |at: usize| {
        t.get(at..at + 2)
            .and_then(|n| n.parse::<u32>().ok()) // weakened: digits, as checked above
            .unwrap_or(0)
    };
    t.get(..10).and_then(Date::parse).is_some()
        && two(11) < 24
        && two(14) < 60
        && two(17) < 60
        && (t.len() == 19 || two(20) * 60 + two(23) < 24 * 60)
}

/// Whether a text is a specimen number as a layout prints one; "" is none read
fn specimen_ok(layout: &str, text: &str) -> bool {
    let tail = |from: usize| {
        text.bytes()
            .skip(from)
            .all(|c| c == b'-' || c.is_ascii_digit() || layout == "quest" && c.is_ascii_uppercase())
    };
    text.is_empty()
        || match layout {
            "quest" => text.len() >= 4 && tail(0),
            "labcorp" => {
                text.len() >= 6 && text.starts_with(|c: char| c.is_ascii_digit()) && tail(1)
            }
            _ => false,
        }
}

fn rows_shaped(value: &Value) -> bool {
    let Some(scan) = exactly(value, &["rows", "unread", "report"]) else {
        return false;
    };
    let items = |name| list_of(scan(name)).filter(|items| items.len() <= MAX_ITEMS);
    let (Some(rows), Some(unread)) = (items("rows"), items("unread")) else {
        return false;
    };
    let report = exactly(scan("report"), &["layout", "provider", "specimen"]).is_some_and(|of| {
        let named = text_of(of("layout"));
        let lay = layouts().into_iter().find(|l| Some(l.name()) == named);
        lay.is_some_and(|lay| {
            within(of("provider"), CELL_CHARS)
                && within(of("specimen"), CELL_CHARS)
                && text_of(of("specimen")).is_some_and(|s| specimen_ok(lay.name(), s))
        })
    });
    let row = |r: &Value| {
        let keys = [
            "ref", "page", "line", "name", "value", "flag", "unit", "range", "panel", "t",
            "source", "checks", "span",
        ];
        exactly(r, &keys).is_some_and(|of| {
            whole_number(of("page"))
                && whole_number(of("line"))
                && ["ref", "name", "value", "flag", "unit", "range", "panel"]
                    .iter()
                    .all(|k| within(of(k), CELL_CHARS))
                && is_time(of("t"))
                && matches!(text_of(of("source")), Some("ocr" | "layer"))
                && list_of(of("checks"))
                    .is_some_and(|c| c.len() <= 6 && c.iter().all(|c| said(c, &CODES)))
                && list_of(of("span")).is_some_and(|s| s.len() == 2 && s.iter().all(whole_number))
        })
    };
    let line = |u: &Value| {
        exactly(u, &["ref", "page", "line", "text", "why"]).is_some_and(|of| {
            within(of("ref"), CELL_CHARS)
                && whole_number(of("page"))
                && whole_number(of("line"))
                && within(of("text"), LINE_CHARS)
                && said(of("why"), &WHY)
        })
    };
    report && rows.iter().all(row) && unread.iter().all(line)
}

// ---------------------------------------------------------------- stray marks

fn is_stray(word: &str) -> bool {
    let mut chars = word.chars();
    let stray = |c: Option<char>| c.is_none_or(|c| STRAY.contains(c));
    !word.is_empty() && stray(chars.next()) && stray(chars.next()) && chars.next().is_none()
}

/// What [`unstray`] holds at once for each byte of a line: its characters with their places, its words, the places kept
/// and the words taken out, each list with room to grow
const UNSTRAY_BYTES: usize = 72;

/// A line without its stray words, and those words. `keep` gets, for each character of the line given back, its place
/// in the one given. Marks before the first word become spaces, so the indent stays; any other goes with one space of
/// its left gap, and a gap of two spaces or more stays one.
fn unstray<'a>(line: &'a str, keep: &mut Vec<usize>) -> (String, Vec<&'a str>) {
    let chars: Vec<(usize, char)> = line.char_indices().collect();
    let count = chars.len();
    // each word's place in characters, its text, and whether it is a stray mark
    let mut words: Vec<(usize, usize, &str, bool)> = Vec::new();
    let mut from = None;
    for (i, &(at, c)) in chars.iter().chain([&(line.len(), ' ')]).enumerate() {
        match (from, is_space(c)) {
            (None, false) => from = Some((i, at)),
            (Some((start, begin)), true) => {
                let word = line.get(begin..at).unwrap_or_default();
                words.push((start, i, word, is_stray(word)));
                from = None;
            }
            _ => {}
        }
    }
    keep.clear();
    if !words.iter().any(|w| w.3) {
        keep.extend(0..count);
        return (line.to_owned(), Vec::new());
    }
    let first_real = words.iter().position(|w| !w.3).unwrap_or(words.len());
    let blank = chars.iter().position(|&(_, c)| c == ' ');
    let mut removed = Vec::new();
    let mut pos = 0;
    let mut i = 0;
    // the places of the gap that stays
    let mut gap: Vec<usize> = Vec::new();
    while let Some(&(start, end, word, stray)) = words.get(i) {
        if !stray {
            keep.extend(pos..end);
            pos = end;
            i += 1;
        } else if i < first_real {
            keep.extend(pos..start);
            if let Some(blank) = blank {
                keep.extend(std::iter::repeat_n(blank, end - start));
            }
            removed.push(word);
            pos = end;
            i += 1;
        } else {
            gap.clear();
            gap.extend(pos..start);
            while let Some(&(_, end, word, true)) = words.get(i) {
                let next = words.get(i + 1).map_or(count, |w| w.0);
                if i + 1 == words.len() {
                    gap.clear();
                } else {
                    let (left, right) = (gap.len(), next - end);
                    let rest = left.saturating_sub(1);
                    let stays = rest.max(right).max(if rest + right >= 2 { 2 } else { 1 });
                    // in place, so a long run of marks isn't gone over once for each
                    gap.extend(end..(end + right).min(end + stays.saturating_sub(left)));
                    gap.truncate(stays);
                }
                removed.push(word);
                pos = next;
                i += 1;
            }
            keep.extend_from_slice(&gap);
        }
    }
    keep.extend(pos..count);
    let mut out = String::with_capacity(line.len());
    for &at in keep.iter() {
        out.extend(chars.get(at).map(|c| c.1));
    }
    (out, removed)
}

/// The runs of marks at a word's edge, as places in the text: a run inside a word is none
fn edge_runs(text: &str) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let mut from = None;
    let mut before = ' ';
    for (at, c) in text.char_indices().chain([(text.len(), ' ')]) {
        if EDGE.contains(c) {
            from.get_or_insert((at, before));
        } else if let Some((start, before)) = from.take()
            && (is_space(before) || is_space(c))
        {
            out.push((start, at));
        }
        before = c;
    }
    out
}

/// The text without the runs `takes` says to take out
fn without(text: &str, takes: impl Fn(usize, &str) -> bool) -> String {
    let mut out = String::with_capacity(text.len());
    let mut kept = 0;
    for (from, to) in edge_runs(text) {
        if takes(from, text.get(from..to).unwrap_or_default()) {
            out.push_str(text.get(kept..from).unwrap_or_default());
            kept = to;
        }
    }
    out.push_str(text.get(kept..).unwrap_or_default());
    out
}

// ---------------------------------------------------------------- what a line holds

const DASHES: [char; 3] = ['-', '–', '—'];

#[derive(Clone, Copy, PartialEq, Eq)]
enum Holds {
    Nothing,
    /// Whole numbers only, which a heading may print too
    Whole,
    /// A decimal or a range, which no heading prints
    Value,
}

/// What number a line holds, by its words. A word holds one when it starts with a digit, after a "(" and a bound's
/// sign; a letter read for a digit ("1O.4") is taken as one, so that a misread lists the line. No number is read here.
fn holds_value(text: &str) -> Holds {
    let digit = |c: char| c.is_ascii_digit();
    let mark = |c: char| matches!(c, '.' | ',') || DASHES.contains(&c);
    let mut found = Holds::Nothing;
    for word in text.split(is_space) {
        let word = word.strip_prefix('(').unwrap_or(word);
        let word = word.strip_prefix(['<', '>', '≤', '≥']).unwrap_or(word);
        if !word.starts_with(digit) {
            continue;
        }
        let end = word
            .find(|c| !(digit(c) || mark(c) || "OolI".contains(c)))
            .unwrap_or(word.len());
        let part = word.get(..end).unwrap_or_default();
        // no digit after a dash past this one: the last of the digit that is found latest
        let last = part.rfind(digit).unwrap_or(0);
        // a dash before a word: "25-HYDROXY"
        let dash = part
            .char_indices()
            .find(|&(at, c)| DASHES.contains(&c) && last < at && at + c.len_utf8() < word.len())
            .map(|(at, _)| at);
        let part = dash.and_then(|at| part.get(..at)).unwrap_or(part);
        if part.contains(mark) {
            return Holds::Value;
        }
        if dash.is_none() {
            found = Holds::Whole;
        }
    }
    found
}

/// The first `most` characters, ending in "…" where the text is longer
fn quoted(text: &str, most: usize) -> Cow<'_, str> {
    if text.chars().nth(most).is_none() {
        return Cow::Borrowed(text);
    }
    let cut: String = text.chars().take(most.saturating_sub(1)).collect();
    Cow::Owned(cut + "…")
}

// ---------------------------------------------------------------- headings and lab codes

/// Whether the layout reads the line for itself: its marks then stay
fn own_line(lay: &dyn Layout, text: &str) -> Result<bool, Stop> {
    let of = lay.patterns();
    for p in [of.end, of.collected, of.provider, of.specimen] {
        if search(p, text)?.is_some() {
            return Ok(true);
        }
    }
    ignored(lay, text)
}

fn ignored(lay: &dyn Layout, text: &str) -> Result<bool, Stop> {
    for p in lay.patterns().ignore {
        if search(p, text)?.is_some() {
            return Ok(true);
        }
    }
    Ok(false)
}

fn trimmed(text: &str) -> &str {
    text.trim_end_matches(is_space)
}

/// A recognised line as the table's headings or a section's heading are matched: without the marks stuck to its words,
/// where that makes it match, and else as it is. A heading changed here holds no digit.
fn heading<'a>(text: &'a str, lay: &dyn Layout) -> Result<Cow<'a, str>, Stop> {
    let bare = without(text, |_, _| true);
    if bare == text || own_line(lay, text)? {
        return Ok(Cow::Borrowed(text));
    }
    let of = lay.patterns();
    if at_start(of.header, trimmed(&bare))?.is_some()
        && at_start(of.header, trimmed(text))?.is_none()
    {
        return Ok(Cow::Owned(bare));
    }
    // a word's trailing colon is kept: "Please Note:" is no section
    let panel = without(text, |at, run| {
        let after_word = text
            .get(..at)
            .and_then(|before| before.chars().next_back())
            .is_some_and(|c| !is_space(c));
        !(run.contains(':') && after_word)
    });
    let one = strip(&panel);
    if !one.is_empty()
        && !one.contains(|c: char| c.is_ascii_digit())
        && cells(one).len() == 1
        && whole(of.panel, one)?.is_some()
        && whole(of.panel, strip(text))?.is_none()
    {
        return Ok(Cow::Owned(panel));
    }
    Ok(Cow::Borrowed(text))
}

/// Whether the layout reads the cells as a result, a flag run into its value set apart or not
fn is_row(lay: &dyn Layout, cells: &[&str]) -> Result<bool, Stop> {
    let mut spaced = String::new();
    Ok(lay.row(cells)?.is_some() || mended(lay, cells, &mut spaced)?.is_some())
}

/// A recognised line without the marks stuck to its last cell, the performing lab's code, where that alone makes the
/// layout read it; and those marks. No result saves the code.
fn lab_cell<'a>(text: Cow<'a, str>, lay: &dyn Layout) -> Result<(Cow<'a, str>, Vec<String>), Stop> {
    let mut parts = cells(&text);
    let Some(last) = parts.last().copied() else {
        return Ok((text, Vec::new()));
    };
    let bare = without(last, |_, _| true);
    if parts.len() < 3 || bare.is_empty() || bare == last || is_row(lay, &parts)? {
        return Ok((text, Vec::new()));
    }
    if let Some(end) = parts.last_mut() {
        *end = &bare;
    }
    if !is_row(lay, &parts)? {
        return Ok((text, Vec::new()));
    }
    let Some(at) = trimmed(&text).rfind(last) else {
        return Ok((text, Vec::new()));
    };
    let mended = format!(
        "{}{bare}{}",
        text.get(..at).unwrap_or_default(),
        text.get(at + last.len()..).unwrap_or_default()
    );
    let specks = edge_runs(last)
        .into_iter()
        .filter_map(|(from, to)| last.get(from..to))
        .map(str::to_owned)
        .collect();
    Ok((Cow::Owned(mended), specks))
}

/// Whether a line outside the results table may be a result: the layout reads it, or it holds a decimal or a range
fn outside_result(text: &str, line: &str, lay: &dyn Layout) -> Result<bool, Stop> {
    if ignored(lay, text)? {
        return Ok(false);
    }
    Ok(is_row(lay, &cells(text))? || holds_value(line) == Holds::Value)
}

/// The first line after page 1's patient block: after the last where the collection date, the ordering provider or the
/// specimen is read
fn after_patient(
    lines: &[(String, Vec<&str>)],
    lay: &dyn Layout,
    b: &mut Budget,
) -> Result<usize, Stop> {
    let of = lay.patterns();
    let mut after = 0;
    for (i, (line, _)) in lines.iter().enumerate() {
        b.cells(work(line))?;
        for p in [of.collected, of.provider, of.specimen] {
            if search(p, line)?.is_some() {
                after = i + 1;
                break;
            }
        }
    }
    Ok(after)
}

// ---------------------------------------------------------------- a result's marks

/// Decimal places of a number as printed, its exponent aside. Neither layout's mark is said, so it is the last point or
/// comma.
fn decimals(printed: &str) -> usize {
    let t = strip(printed).split(['e', 'E']).next().unwrap_or_default();
    match t.rfind(['.', ',']) {
        None => 0,
        Some(at) => {
            let after = t.get(at + 1..).unwrap_or_default();
            after.chars().filter(|&c| decimal(c).is_some()).count()
        }
    }
}

/// Printed as a number that can't be read, or one or two letters alone
fn not_number(value: &str) -> bool {
    let v = strip(value);
    is_number(value) && value_number_of(value, DecimalComma::No).is_none()
        || (1..=2).contains(&v.len()) && v.bytes().all(|c| c.is_ascii_alphabetic())
}

pub(super) fn object(fields: Vec<(&'static str, Value)>) -> Value {
    Value::Object(fields.into_iter().map(|(k, v)| (Key::from(k), v)).collect())
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn reason(code: &str, words: String) -> Value {
    object(vec![("code", text(code)), ("words", Value::Str(words))])
}

/// A result's cells as read
struct Cells<'a> {
    name: &'a str,
    value: &'a str,
    flag: &'a str,
    unit: &'a str,
    range: &'a str,
}

/// The place of each word of a line, in characters, with how sure its recognition was; None where the page has none.
/// An entry that isn't one is left out.
fn confidences(
    marks: Option<&Value>,
    line: usize,
    length: usize,
    b: &mut Budget,
) -> Result<Vec<(usize, usize, f64)>, Stop> {
    let words = marks
        .and_then(list_of)
        .and_then(|page| page.get(line))
        .and_then(list_of)
        .unwrap_or_default();
    b.cells(words.len())?;
    let place = |v: &Value| match v {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(), // weakened: one below 0 is no place
        _ => None,
    };
    let mut out = Vec::new();
    for word in words {
        let Some([s, e, c]) = list_of(word) else {
            continue;
        };
        let c = match c {
            Value::Int(Int::Small(n)) => *n as f64,
            Value::Int(Int::Big(digits)) if digits.starts_with('-') => f64::NEG_INFINITY,
            Value::Int(Int::Big(_)) => f64::INFINITY,
            Value::Float(c) | Value::Decimal(c, _) if !c.is_nan() => *c,
            _ => continue,
        };
        let (Some(s), Some(e)) = (place(s), place(e)) else {
            continue;
        };
        if s < e && e <= length {
            b.hold(2 * size_of::<(usize, usize, f64)>())?;
            out.push((s, e, c));
        }
    }
    Ok(out)
}

/// What to say of the least sure word of a line, stray marks apart
fn unsure(line: &str, marks: &[(usize, usize, f64)]) -> Option<String> {
    let starts: Vec<usize> = line.char_indices().map(|c| c.0).collect();
    let byte = |at: usize| starts.get(at).copied().unwrap_or(line.len());
    let word = |s: usize, e: usize| line.get(byte(s)..byte(e)).unwrap_or_default();
    let mut least: Option<(usize, usize, f64)> = None;
    for &(s, e, c) in marks {
        // a stray word is two characters at most
        if e - s <= 2 && is_stray(word(s, e)) {
            continue;
        }
        if least.is_none_or(|(_, _, l)| c < l) {
            least = Some((s, e, c));
        }
    }
    let (s, e, _) = least.filter(|l| l.2 < UNSURE_BELOW)?;
    let w = quoted(word(s, e), 60);
    Some(format!(
        "Text recognition was unsure of \"{w}\" on this line."
    ))
}

fn glued_words(cell: &str) -> String {
    format!(
        "The value and its flag were read run together (\"{}\").",
        quoted(cell, 60)
    )
}

/// The doubts of one recognised result, each with its code
fn checks(r: &Cells, unsure: Option<String>, glued: Option<&str>, specks: &[&str]) -> Vec<Value> {
    let mut out = Vec::new();
    let mut say = |code, words| out.push(reason(code, words));
    let (qv, qr, qf) = (quoted(r.value, 60), quoted(r.range, 60), quoted(r.flag, 60));
    if let Some(words) = unsure {
        say("unsure", words);
    }
    let cmp = comparator(r.value);
    let x = value_number_of(r.value, DecimalComma::No);
    let (range, rest) = range_part(r.range, DecimalComma::No);
    let (mut lo, mut hi, mut edge) = range_text(r.range, DecimalComma::No);
    // the cell is the range and nothing else
    if !range.is_empty() && !rest.is_empty() {
        (lo, hi, edge) = (None, None, Edge::None);
    }
    if let (Some(x), None, Some(lo), Some(hi)) = (x, bound_at(r.value, spaces(r.value, 0)), lo, hi)
    {
        let (x, lo, hi) = (x.value, lo.value, hi.value);
        let inside = |y: f64| lo <= y && y <= hi;
        if lo < hi && !inside(x) {
            let big = [(10.0, "ten times"), (100.0, "a hundred times")]
                .into_iter()
                .find(|f| inside(x / f.0));
            let small = [(10.0, "a tenth"), (100.0, "a hundredth")]
                .into_iter()
                .find(|f| inside(x * f.0));
            if let Some((_, times)) = big {
                say(
                    "tenfold",
                    format!(
                        "Read as \"{qv}\", about {times} the printed range ({qr}). A lost decimal point reads this way."
                    ),
                );
            } else if let Some((_, part)) = small {
                say(
                    "tenfold",
                    format!(
                        "Read as \"{qv}\", about {part} of the printed range ({qr}). A missed digit or a misplaced \
                         decimal point reads this way."
                    ),
                );
            }
        }
    }
    let ranged = lo.is_some() || hi.is_some();
    if x.is_some() && ranged {
        let want = numbers(r.range).map(decimals).max().unwrap_or(0);
        let from = spaces(r.value, 0);
        let from = spaces(r.value, bound_at(r.value, from).unwrap_or(from));
        let got = decimals(r.value.get(from..).unwrap_or_default());
        // fewer than the range's, any against whole numbers, or two more
        if got < want || want == 0 && got > 0 || got >= want + 2 {
            let none = |n: usize, none: &str| {
                if n == 0 {
                    none.to_owned()
                } else {
                    n.to_string()
                }
            };
            let s = if got == 1 { "" } else { "s" };
            let (got, want) = (none(got, "no"), none(want, "none"));
            say(
                "decimals",
                format!(
                    "Read as \"{qv}\" with {got} decimal place{s}, where the printed range ({qr}) has {want}."
                ),
            );
        }
        let printed = (!r.flag.is_empty())
            .then(|| way(&flag_word(r.flag)))
            .flatten();
        let by = range_flag(x, &Bounds { lo, hi, edge }, cmp);
        if printed.is_some_and(|p| p != by) {
            say(
                "flag",
                format!(
                    "Read with the flag \"{qf}\", which doesn't fit \"{qv}\" against the printed range ({qr})."
                ),
            );
        } else if r.flag.is_empty() && !by.is_empty() {
            say(
                "flag",
                format!("Read with no flag, though \"{qv}\" is outside the printed range ({qr})."),
            );
        }
    }
    if x.is_some() && !ranged {
        say(
            "norange",
            "Its range wasn't read, so the value couldn't be checked against it: compare it with the report."
                .to_owned(),
        );
    }
    if let Some(cell) = glued {
        say("glued", glued_words(cell));
    }
    if !specks.is_empty() {
        let shown: Vec<String> = specks
            .iter()
            .take(5)
            .map(|t| format!("\"{}\"", quoted(t, 10)))
            .collect();
        let mut shown = shown.join(", ");
        if specks.len() > 5 {
            shown.push_str(&format!(" and {} more", specks.len() - 5));
        }
        say(
            "stray",
            format!(
                "Stray marks were read on this line ({shown}). Specks on a page can hide a decimal point."
            ),
        );
    }
    out
}

/// The value's characters in the line as given: those of the first cell after the name that starts with it. `keep` gives
/// each character of the cleaned line its place there.
fn value_span(line: &str, value: &str, keep: &[usize]) -> [usize; 2] {
    // cells as places in characters, with their bytes
    let mut parts: Vec<(usize, usize, usize, usize)> = Vec::new();
    let (mut spaces, mut open) = (0, false);
    for (i, (at, c)) in line.char_indices().enumerate() {
        if is_space(c) {
            spaces += 1;
            continue;
        }
        match parts.last_mut() {
            Some(last) if open && spaces < 2 => (last.1, last.3) = (i + 1, at + c.len_utf8()),
            _ => parts.push((i, i + 1, at, at + c.len_utf8())),
        }
        (spaces, open) = (0, true);
    }
    let place = |at: usize| keep.get(at).copied().unwrap_or(0);
    let tried = parts.get(1..).filter(|t| !t.is_empty()).unwrap_or(&parts);
    let long = value.chars().count();
    for &(s, _, from, to) in tried {
        if line
            .get(from..to)
            .is_some_and(|cell| cell.starts_with(value))
        {
            return match long {
                0 => [place(s), place(s)],
                long => [place(s), place(s + long - 1) + 1],
            };
        }
    }
    let (s, e) = parts
        .get(1)
        .or_else(|| parts.first())
        .map_or((0, 0), |p| (p.0, p.1));
    if e > s {
        [place(s), place(e - 1) + 1]
    } else {
        [0, 0]
    }
}

// ---------------------------------------------------------------- reading a document's pages

/// A page of a scan as it is read
pub(super) struct Page<'a> {
    pub lines: Vec<&'a str>,
    /// Read by text recognition, not the PDF's own text
    pub recognised: bool,
    /// "ocr", "layer" or nothing
    pub source: Option<&'a str>,
    pub marks: Option<&'a Value>,
}

/// What was read of the pages
pub(super) struct Got {
    pub rows: Vec<Value>,
    pub unread: Vec<Value>,
    pub report: Report,
}

/// A line as one line of text: a line break inside it is a space, so that the count of lines stays
fn flat(line: &str) -> Cow<'_, str> {
    if line.contains(['\r', '\n']) {
        Cow::Owned(line.replace(['\r', '\n'], " "))
    } else {
        Cow::Borrowed(line)
    }
}

/// A page's lines cleaned: each with the stray words taken out of it
type Clean<'a> = Vec<(String, Vec<&'a str>)>;

/// The layouts that know page 1's lines. A recognised page is also shown to each with the marks read past, so specks on
/// the table's headings don't keep the report from being known.
pub(super) fn known(
    lines: &[&str],
    recognised: bool,
    b: &mut Budget,
) -> Result<Vec<&'static dyn Layout>, Stop> {
    let held = b.held();
    let mut out = knowing_joined(lines, b)?;
    if out.is_empty() && recognised {
        let mut keep = Vec::new();
        for lay in layouts() {
            let mut seen = Vec::new();
            for line in lines {
                let line = flat(line);
                b.cells(work(&line))?;
                let cleaning = b.held();
                b.hold(line.len().saturating_mul(UNSTRAY_BYTES))?;
                let clean = unstray(&line, &mut keep).0;
                let clean = heading(&clean, lay)?.into_owned();
                b.give_back(cleaning);
                b.hold(block(clean.len()) + size_of::<String>())?;
                seen.push(clean);
            }
            let page = seen.join("\n");
            b.hold(block(page.len()))?;
            let page = report::unreturned(&page);
            if lay.known(&report::lines(&page))? {
                out.push(lay);
            }
        }
    }
    b.give_back(held);
    Ok(out)
}

fn knowing_joined(lines: &[&str], b: &mut Budget) -> Result<Vec<&'static dyn Layout>, Stop> {
    let size: usize = lines.iter().map(|l| l.len() + 1).sum();
    b.hold(block(size))?;
    knowing(&lines.join("\n"), b)
}

/// A line not read, to be listed
struct Missed {
    at: Place,
    text: String,
    why: Value,
}

/// The reading of pages that has their cleaned lines
struct Pages<'p, 'a> {
    pages: &'p [Page<'a>],
    flats: &'p [Vec<Cow<'a, str>>],
    clean: Vec<Clean<'p>>,
    /// Each page's lines that hold anything, by their place
    texts: Vec<Vec<usize>>,
    missed: Vec<Missed>,
}

fn because(code: &str) -> Value {
    let words = match code {
        "no_table" => {
            "The results table's headings weren't read on this page, so this line wasn't read as a result."
        }
        "panel_digits" => {
            "This line looks like a section heading but holds numbers: if it is a result, enter it."
        }
        "panel_empty" => "Nothing was read under this heading: check the report for results here.",
        "undated" => {
            "We couldn't read when these results were collected: enter the date and the result."
        }
        "outside_table" => {
            "This line is outside the results table, so it wasn't read as a result: if it is a result, enter it."
        }
        _ => "This line is in the results table, but it couldn't be read as a result.",
    };
    reason(code, words.to_owned())
}

impl Pages<'_, '_> {
    fn recognised(&self, page: usize) -> bool {
        page.checked_sub(1)
            .and_then(|p| self.pages.get(p))
            .is_some_and(|p| p.recognised)
    }

    /// The place among the page's lines of the `n`th that holds anything
    fn line_of(&self, (p, n): Place) -> usize {
        let texts = p.checked_sub(1).and_then(|p| self.texts.get(p));
        texts
            .and_then(|t| n.checked_sub(1).and_then(|n| t.get(n)))
            .copied()
            .unwrap_or(0)
    }

    fn original(&self, p: usize, i: usize) -> &str {
        let lines = p.checked_sub(1).and_then(|p| self.flats.get(p));
        lines.and_then(|l| l.get(i)).map_or("", |l| l)
    }

    fn list_as(&mut self, p: usize, i: usize, why: Value, b: &mut Budget) -> Result<(), Stop> {
        let line = quoted(strip(self.original(p, i)), LINE_CHARS).into_owned();
        b.hold(block(line.len()) + heap(&why) + 2 * size_of::<Missed>())?;
        self.missed.push(Missed {
            at: (p, i + 1),
            text: line,
            why,
        });
        Ok(())
    }

    fn list(&mut self, p: usize, i: usize, code: &str, b: &mut Budget) -> Result<(), Stop> {
        self.list_as(p, i, because(code), b)
    }
}

/// A document's pages cleaned of their stray marks, and what the report is read from
struct Cleaned<'p> {
    clean: Vec<Clean<'p>>,
    /// Each page's lines that hold anything, by their place
    texts: Vec<Vec<usize>>,
    /// The lines the report is read from, each page's and each page's joined
    fed: Vec<Vec<String>>,
    joined: Vec<Option<String>>,
    /// The marks taken off a lab's code, by page and line
    coded: HashMap<(usize, usize), Vec<String>>,
    /// The line of each page's table headings
    headed: Vec<Option<usize>>,
}

fn cleaned<'p>(
    pages: &[Page],
    flats: &'p [Vec<Cow<str>>],
    lay: &dyn Layout,
    b: &mut Budget,
) -> Result<Cleaned<'p>, Stop> {
    let mut keep = Vec::new();
    let mut clean = Vec::with_capacity(pages.len());
    let mut texts = Vec::with_capacity(pages.len());
    // the lines the report is read from: headings matched through specks, a lab code's specks dropped
    let mut fed = Vec::with_capacity(pages.len());
    let mut joined = Vec::with_capacity(pages.len());
    let mut coded: HashMap<(usize, usize), Vec<String>> = HashMap::new();
    let mut headed = Vec::with_capacity(pages.len());
    for (p, (page, lines)) in pages.iter().zip(flats).enumerate() {
        let mut got: Clean = Vec::with_capacity(lines.len());
        let mut holding = Vec::new();
        let mut read: Vec<String> = Vec::with_capacity(lines.len());
        let mut table = None;
        for (i, line) in lines.iter().enumerate() {
            b.cells(work(line))?;
            let (text, removed) = if page.recognised {
                let held = b.held();
                b.hold(line.len().saturating_mul(UNSTRAY_BYTES))?;
                let got = unstray(line, &mut keep);
                b.give_back(held);
                got
            } else {
                (line.clone().into_owned(), Vec::new())
            };
            b.hold(block(text.len()) + removed.len() * size_of::<&str>() + 64)?;
            if !strip(&text).is_empty() {
                holding.push(i);
            }
            let mut said = Cow::Borrowed(text.as_str());
            if page.recognised {
                said = heading(&text, lay)?;
                let (mended, specks) = lab_cell(said, lay)?;
                said = mended;
                if !specks.is_empty() {
                    b.hold(specks.iter().map(|s| block(s.len()) + 48).sum())?;
                    coded.insert((p, i), specks);
                }
            }
            if table.is_none() && at_start(lay.patterns().header, trimmed(&said))?.is_some() {
                table = Some(i);
            }
            b.hold(block(said.len()) + size_of::<String>())?;
            read.push(said.into_owned());
            got.push((text, removed));
        }
        let page_text: Vec<&str> = holding
            .iter()
            .filter_map(|&i| read.get(i).map(String::as_str))
            .collect();
        b.hold(page_text.iter().map(|l| l.len() + 1).sum())?;
        joined.push(Some(page_text.join("\n")));
        headed.push(table);
        fed.push(read);
        clean.push(got);
        texts.push(holding);
    }
    Ok(Cleaned {
        clean,
        texts,
        fed,
        joined,
        coded,
        headed,
    })
}

/// A line at a heading's place that isn't read ends its section: the rows after it name none
fn end_sections(at: &[Place], seen: &[(Mark, Place)], results: &mut [Found], all: &Pages) {
    let mut events: Vec<(Place, bool, usize, Mark)> = Vec::new();
    events.extend(
        at.iter()
            .enumerate()
            .map(|(k, &at)| (at, false, k, Mark::Panel)),
    );
    events.extend(seen.iter().map(|&(mark, at)| (at, true, 0, mark)));
    events.sort_by_key(|e| (e.0, e.1, e.2));
    let mut clear = false;
    for ((p, _), is_mark, k, mark) in events {
        if is_mark && mark == Mark::Panel {
            clear = false;
        } else if is_mark && mark == Mark::Loose && all.recognised(p) {
            clear = true;
        } else if !is_mark
            && clear
            && let Some(result) = results.get_mut(k)
        {
            result.panel.clear();
        }
    }
}

/// The lines of recognised pages that the reading passed over and that may be results
fn list_passed_over(
    all: &mut Pages,
    at: &[Place],
    seen: &[(Mark, Place)],
    headed: &[Option<usize>],
    fed: &[Vec<String>],
    lay: &dyn Layout,
    b: &mut Budget,
) -> Result<(), Stop> {
    // the rows that were read, dated or not, and the headings, by their places
    let mut under: Vec<Place> = at.to_vec();
    under.extend(seen.iter().filter(|s| s.0 == Mark::Undated).map(|s| s.1));
    under.sort_unstable();
    let heads: Vec<Place> = seen
        .iter()
        .filter(|s| s.0 == Mark::Panel)
        .map(|s| s.1)
        .collect();
    b.hold((under.len() + heads.len() + at.len() + seen.len()) * 4 * size_of::<Place>())?;

    let mut patient = None;
    for &(mark, place) in seen {
        let p = place.0;
        if !all.recognised(p) || mark == Mark::Loose {
            continue;
        }
        let i = all.line_of(place);
        let code = match mark {
            Mark::Above | Mark::Outside => {
                let Some(table) = p
                    .checked_sub(1)
                    .and_then(|p| headed.get(p).copied())
                    .flatten()
                else {
                    // a page without its headings is listed whole
                    continue;
                };
                if mark == Mark::Above && p == 1 {
                    let after = match patient {
                        Some(after) => after,
                        None => {
                            let above = all.clean.first().and_then(|page| page.get(..table));
                            after_patient(above.unwrap_or_default(), lay, b)?
                        }
                    };
                    patient = Some(after);
                    if i < after {
                        continue;
                    }
                }
                b.cells(work(all.original(p, i)))?;
                let text = all.clean.get(p - 1).and_then(|page| page.get(i));
                if !outside_result(text.map_or("", |t| &t.0), all.original(p, i), lay)? {
                    continue;
                }
                "outside_table"
            }
            Mark::Panel if holds_value(all.original(p, i)) == Holds::Nothing => {
                let next = heads.get(heads.partition_point(|&h| h <= place));
                let next = next.filter(|h| h.0 == p).map(|h| h.1);
                let below = under.get(under.partition_point(|&u| u <= place));
                if below.is_some_and(|u| u.0 == p && next.is_none_or(|next| u.1 < next)) {
                    continue;
                }
                "panel_empty"
            }
            // a whole number: kept as the section, and listed, as it may be a result
            Mark::Panel => "panel_digits",
            Mark::Heading => {
                let said = p
                    .checked_sub(1)
                    .and_then(|p| fed.get(p))
                    .and_then(|page| page.get(i));
                let long = said.is_some_and(|l| strip(l).chars().nth(CELL_CHARS).is_some());
                if long { "not_result" } else { "panel_digits" }
            }
            Mark::Undated => "undated",
            Mark::Loose => continue,
        };
        all.list(p, i, code, b)?;
    }
    Ok(())
}

/// Every line of a recognised page whose table headings weren't read
fn list_untabled(
    all: &mut Pages,
    headed: &[Option<usize>],
    lay: &dyn Layout,
    b: &mut Budget,
) -> Result<(), Stop> {
    for (p, page) in all.pages.iter().enumerate() {
        if page.source != Some("ocr") || headed.get(p).copied().flatten().is_some() {
            continue;
        }
        let from = match all.clean.get(p) {
            Some(lines) if p == 0 => after_patient(lines, lay, b)?,
            _ => 0,
        };
        for i in from..page.lines.len() {
            if !strip(all.original(p + 1, i)).is_empty() {
                all.list(p + 1, i, "no_table", b)?;
            }
        }
    }

    Ok(())
}

/// The rows of the results, each with its doubts; one whose line can't be a row is listed as not read
fn result_rows(
    all: &mut Pages,
    results: &[Found],
    at: &[Place],
    glued: &[Option<String>],
    coded: &HashMap<(usize, usize), Vec<String>>,
    b: &mut Budget,
) -> Result<Vec<Value>, Stop> {
    let mut keep = Vec::new();
    let mut rows = Vec::new();
    for ((r, &place), glued) in results.iter().zip(at).zip(glued) {
        let (p, _) = place;
        let i = all.line_of(place);
        let long = [&r.name, &r.value, &r.flag, &r.unit, &r.range, &r.panel]
            .iter()
            .any(|cell| cell.chars().nth(CELL_CHARS).is_some());
        if long {
            // listed to be typed in, never cut
            all.list(p, i, "not_result", b)?;
            continue;
        }
        let Some(page) = p.checked_sub(1).and_then(|p| all.pages.get(p)) else {
            continue;
        };
        if page.recognised && not_number(&r.value) {
            let why = format!(
                "Its value was read as \"{}\", which isn't a number as printed.",
                r.value
            );
            all.list_as(p, i, reason("not_number", why), b)?;
            continue;
        }
        let original = all.original(p, i);
        b.cells(work(original))?;
        let held = b.held();
        b.hold(original.len().saturating_mul(UNSTRAY_BYTES))?;
        let (text_read, removed) = if page.recognised {
            unstray(original, &mut keep)
        } else {
            keep.clear();
            keep.extend(0..original.chars().count());
            (original.to_owned(), Vec::new())
        };
        let cells = Cells {
            name: &r.name,
            value: &r.value,
            flag: &r.flag,
            unit: &r.unit,
            range: &r.range,
        };
        let found = if page.recognised {
            let marks = confidences(page.marks, i, original.chars().count(), b)?;
            let coded = coded.get(&(p - 1, i)).map_or(&[][..], Vec::as_slice);
            let mut specks: Vec<&str> = removed;
            specks.extend(coded.iter().map(String::as_str));
            // and those stuck to a cell's word: "mmol/L:"
            for cell in [cells.name, cells.value, cells.flag, cells.unit, cells.range] {
                let runs = edge_runs(cell).into_iter();
                specks.extend(runs.filter_map(|(from, to)| cell.get(from..to)));
            }
            checks(&cells, unsure(original, &marks), glued.as_deref(), &specks)
        } else {
            let glued = glued.as_deref();
            glued
                .map(|cell| reason("glued", glued_words(cell)))
                .into_iter()
                .collect()
        };
        let span = value_span(&text_read, &r.value, &keep);
        b.give_back(held);
        let row = object(vec![
            ("ref", Value::Str(format!("r{}", rows.len() + 1))),
            ("page", int(p)),
            ("line", int(i + 1)),
            ("name", text(&r.name)),
            ("value", text(&r.value)),
            ("flag", text(&r.flag)),
            ("unit", text(&r.unit)),
            ("range", text(&r.range)),
            ("panel", text(&r.panel)),
            ("t", text(&r.t)),
            ("source", page.source.map_or(Value::Null, text)),
            ("checks", Value::Array(found)),
            ("span", Value::Array(span.map(int).into())),
        ]);
        b.hold(heap(&row) + size_of::<Value>())?;
        rows.push(row);
    }

    Ok(rows)
}

/// The lines not read, in page and line order
fn unread_items(mut missed: Vec<Missed>, b: &mut Budget) -> Result<Vec<Value>, Stop> {
    missed.sort_by_key(|m| m.at);
    let mut unread = Vec::with_capacity(missed.len());
    for (k, m) in (1..).zip(missed) {
        let item = object(vec![
            ("ref", Value::Str(format!("u{k}"))),
            ("page", int(m.at.0)),
            ("line", int(m.at.1)),
            ("text", Value::Str(m.text)),
            ("why", m.why),
        ]);
        b.hold(heap(&item) + size_of::<Value>())?;
        unread.push(item);
    }
    Ok(unread)
}

/// The results read from a document's pages with their marks, and the table's lines not read
pub(super) fn read(
    pages: &[Page],
    lay: &dyn Layout,
    names: &LabNames,
    b: &mut Budget,
) -> Result<Got, Stop> {
    let mut flats = Vec::with_capacity(pages.len());
    for page in pages {
        let lines: Vec<Cow<str>> = page.lines.iter().map(|line| flat(line)).collect();
        for line in &lines {
            b.cells(work(line))?;
            b.hold(size_of::<Cow<str>>())?;
            if let Cow::Owned(line) = line {
                b.hold(block(line.len()))?;
            }
        }
        flats.push(lines);
    }
    let Cleaned {
        clean,
        texts,
        fed,
        joined,
        coded,
        headed,
    } = cleaned(pages, &flats, lay, b)?;
    let mut all = Pages {
        pages,
        flats: &flats,
        clean,
        texts,
        missed: Vec::new(),
    };
    let taken = |p: usize, text: &str| {
        text.chars().nth(CELL_CHARS).is_none()
            && !(all.recognised(p) && holds_value(text) == Holds::Value)
    };
    let mut listed = Listed::new(&taken);
    let mut report = report::read(lay, &joined, names, Some(&mut listed), b)?;
    let Listed {
        at,
        glued,
        seen,
        unmatched,
        ..
    } = listed;
    let mut results = std::mem::take(&mut report.results);

    end_sections(&at, &seen, &mut results, &all);
    list_passed_over(&mut all, &at, &seen, &headed, &fed, lay, b)?;
    for &place in &unmatched {
        if all.recognised(place.0) {
            let i = all.line_of(place);
            all.list(place.0, i, "not_result", b)?;
        }
    }
    // a note quotes the line as it was read
    for (p, line, said) in &mut report.quoted {
        let i = all.line_of((*p, *line));
        *line = i + 1;
        *said = strip(all.original(*p, i)).to_owned();
        b.hold(block(said.len()))?;
    }
    list_untabled(&mut all, &headed, lay, b)?;
    let rows = result_rows(&mut all, &results, &at, &glued, &coded, b)?;
    let unread = unread_items(std::mem::take(&mut all.missed), b)?;
    Ok(Got {
        rows,
        unread,
        report,
    })
}
