//! One row read as a result, and what a comma is in a file, as `server/importers/csv_labs.py` does both. It knows
//! nothing of files, so that hand entry reads a typed row as a spreadsheet's is read.
//!
//! A cell is of any length, so each of 0.4.2's patterns is a scanner written by hand that goes over its text once.

use std::fmt;

use pycompat::float_repr;
use pycompat::repr::repr;
use pycompat::text::{decimal, first, is_space, lower, strip};

use super::dates::{Order, timestamp};
use super::names::LabNames;
use super::number::{
    Comparator, DecimalComma, Number, comparator, decimal_mark, number_text, numbers, value_parts,
};
use super::ranges::{
    Bounds, Edge, bare_range, kept_flag, range_edge, range_part, range_text, report_flag,
};
use super::units::after_number;
use crate::import::Field;

/// What of a row was kept as written, or is to be looked at
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Kept {
    Value,
    Range,
    Text,
    Comma,
}

/// What a 64-bit allocator takes for a text of its own: its bytes and 8, in steps of 16, 32 at least; nothing for an
/// empty one
pub(crate) fn block(bytes: usize) -> usize {
    if bytes == 0 {
        0
    } else {
        (bytes.saturating_add(8 + 15) & !15).max(32)
    }
}

/// What a result's texts take beside it
pub(crate) fn heap(r: &LabResult) -> usize {
    let texts = [
        &r.t,
        &r.test,
        &r.reported,
        &r.unit,
        &r.range,
        &r.flag,
        &r.kept,
        &r.panel,
        &r.lab,
        &r.loinc,
    ];
    let unread = r.unread.iter().map(|(_, said)| block(said.capacity()));
    texts
        .iter()
        .map(|t| block(t.capacity()))
        .chain(unread)
        .fold(
            r.unread
                .capacity()
                .saturating_mul(size_of::<(Kept, String)>()),
            usize::saturating_add,
        )
}

/// A row's cells by field, each trimmed, "" for none
#[derive(Clone, Copy, Default)]
pub struct RowIn<'a> {
    pub date: &'a str,
    pub time: &'a str,
    pub test: &'a str,
    pub value: &'a str,
    pub unit: &'a str,
    pub range: &'a str,
    pub low: &'a str,
    pub high: &'a str,
    pub flag: &'a str,
    pub panel: &'a str,
    pub lab: &'a str,
    pub loinc: &'a str,
}

impl<'a> RowIn<'a> {
    pub fn get(&self, f: Field) -> &'a str {
        match f {
            Field::Date => self.date,
            Field::Time => self.time,
            Field::Test => self.test,
            Field::Value => self.value,
            Field::Unit => self.unit,
            Field::Range => self.range,
            Field::Low => self.low,
            Field::High => self.high,
            Field::Flag => self.flag,
            Field::Panel => self.panel,
            Field::Lab => self.lab,
            Field::Loinc => self.loinc,
        }
    }
}

#[derive(Clone, PartialEq)]
pub struct LabResult {
    /// When, as stored
    pub t: String,
    pub test: String,
    /// The number, where the value is one
    pub x: Option<Number>,
    pub cmp: Comparator,
    pub reported: String,
    pub unit: String,
    /// The range as printed
    pub range: String,
    pub lo: Option<Number>,
    pub hi: Option<Number>,
    pub edge: Edge,
    pub flag: String,
    pub kept: String,
    pub panel: String,
    pub lab: String,
    pub loinc: String,
    /// What was kept as written, to be said
    pub unread: Vec<(Kept, String)>,
}

/// The name alone: every text of it may quote the file
impl fmt::Debug for LabResult {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("LabResult")
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SkipWhy {
    NoTest,
    NoDate,
    DateUnread,
    NoValue,
}

#[derive(Clone, PartialEq, Eq)]
pub struct Skipped {
    pub why: SkipWhy,
    /// What the warning adds after the row's place; it may quote the row
    pub note: String,
}

/// Characters of a cell a warning quotes (0.4.2's `SAID_PATH`)
const SAID_CELL: usize = 80;

/// A cell as a warning quotes it, cut where long (0.4.2's `_said`)
pub fn cell_said(text: &str) -> String {
    if first(text, SAID_CELL).len() == text.len() {
        return repr(text);
    }
    repr(&format!("{}…", first(text, SAID_CELL - 1)))
}

fn is_decimal(c: char) -> bool {
    decimal(c).is_some()
}

/// Whether a text is shaped as a unit after a number (0.4.2's `_UNIT_RE`); public for its test
#[doc(hidden)]
pub fn unit_shaped(s: &str) -> bool {
    let letter = |c: char| c.is_ascii_alphabetic() || matches!(c, '%' | 'µ' | 'μ');
    // the letter it must hold is looked for on its first line
    s.split('\n')
        .next()
        .is_some_and(|line| line.contains(letter))
        && s.chars().all(|c| {
            letter(c) || c.is_ascii_digit() || matches!(c, '/' | '^' | '*' | '.') || is_space(c)
        })
}

/// The flag a text ends in, after a space or alone, a "*" after it or not (0.4.2's `_TRAILING_FLAG`); public for its
/// test
#[doc(hidden)]
pub fn trailing_flag(rest: &str) -> Option<&str> {
    let s = rest
        .strip_suffix("*\n")
        .or_else(|| rest.strip_suffix('*'))
        .unwrap_or(rest);
    let word = s.trim_end_matches(is_space).rsplit(is_space).next()?;
    // in either case as `re` has it, which takes a dotted capital and a dotless small "i" for "i"
    let is = |wanted: &str| {
        word.chars().count() == wanted.len()
            && word.chars().zip(wanted.chars()).all(|(c, w)| {
                c.eq_ignore_ascii_case(&w) || w == 'i' && matches!(c, '\u{130}' | '\u{131}')
            })
    };
    (matches!(word, "HH" | "LL" | "H" | "L") || is("high") || is("low")).then_some(word)
}

/// A value taken apart and read
#[derive(Default)]
struct Reported<'a> {
    x: Option<Number>,
    cmp: Option<Comparator>,
    /// What follows the number, and whether no space stands between
    rest: &'a str,
    touching: bool,
    /// It is printed as a number that can't be read
    unread: bool,
}

/// A value like "<5", "4,5" or "18.1 H" (0.4.2's `_value`)
fn value(s: &str, c: DecimalComma) -> Reported<'_> {
    let Some(parts) = value_parts(strip(s)) else {
        return Reported::default();
    };
    let Some(x) = number_text(parts.number, c) else {
        return Reported {
            unread: parts.rest.is_empty() || unit_shaped(parts.rest),
            ..Reported::default()
        };
    };
    Reported {
        x: Some(x),
        cmp: Some(comparator(parts.comparator)),
        rest: parts.rest,
        touching: parts.touching,
        unread: false,
    }
}

/// A limit as a range built from two columns prints it (Python's `str` of the number)
fn printed_limit(n: Number) -> String {
    if n.whole {
        format!("{:.0}", n.value)
    } else {
        float_repr(n.value)
    }
}

/// `bounds`: the file has a low or a high column
pub fn read_row(
    r: &RowIn,
    c: DecimalComma,
    o: &Order,
    bounds: bool,
    n: &LabNames,
) -> Result<LabResult, Skipped> {
    let skip = |why, note| Err(Skipped { why, note });
    if r.test.is_empty() {
        return skip(SkipWhy::NoTest, String::new());
    }
    if r.date.is_empty() {
        return skip(SkipWhy::NoDate, String::new());
    }
    let Some(t) = timestamp(r.date, r.time, o) else {
        return skip(SkipWhy::DateUnread, format!(" ({})", cell_said(r.date)));
    };
    if r.value.is_empty() {
        return skip(SkipWhy::NoValue, String::new());
    }
    let mut read = value(r.value, c);
    let mut unread = Vec::new();
    if read.unread {
        unread.push((Kept::Value, r.value.to_owned()));
    }
    let mut unit = r.unit.to_owned();
    let mut flag_text = r.flag.to_owned();
    if read.x.is_some() && !read.rest.is_empty() {
        if let Some(after) = after_number(read.rest, &unit, read.touching, r.test, n) {
            // "5.2 mg/dL", "18.1 H", "18.1 g/dL H"
            if unit.is_empty() {
                unit = after.unit;
            }
            if flag_text.is_empty() {
                flag_text = after.flag;
            }
        } else {
            // "1 of 3", "2+ casts", "1O.2", "9 or 90": text, never its first number
            read.x = None;
            if flag_text.is_empty() {
                flag_text = trailing_flag(read.rest).unwrap_or_default().to_owned();
            }
        }
    }
    let x = read.x;
    let cmp = read.cmp.filter(|_| x.is_some()).unwrap_or(Comparator::None);

    let mut printed = r.range.to_owned();
    let bare = bare_range(r.range);
    let (mut lo, mut hi, _) = range_text(bare, c);
    let mut range_unread = lo.is_none() && hi.is_none() && !range_part(bare, c).0.is_empty();
    if range_unread {
        unread.push((Kept::Range, printed.clone()));
    }
    let mut built = None;
    if bounds {
        let (low, high) = (number_text(r.low, c), number_text(r.high, c));
        for (cell, limit) in [(r.low, low), (r.high, high)] {
            if limit.is_none() && cell.chars().any(is_decimal) {
                unread.push((Kept::Range, cell.to_owned()));
                range_unread = true;
            }
        }
        (lo, hi) = (low.or(lo), high.or(hi));
        if printed.is_empty() {
            printed = match (lo.map(printed_limit), hi.map(printed_limit)) {
                (Some(lo), Some(hi)) => format!("{lo} - {hi}"),
                (Some(lo), None) => format!(">={lo}"),
                (None, Some(hi)) => format!("<={hi}"),
                (None, None) => String::new(),
            };
            built = Some(printed.as_str());
        }
    }
    // "adult 0-4", "see note 2"
    if lo.is_none() && hi.is_none() && !range_unread && printed.chars().any(is_decimal) {
        unread.push((Kept::Range, printed.clone()));
    }
    let edge = range_edge(built.unwrap_or(bare), lo, hi, c);
    let limits = Bounds { lo, hi, edge };
    let flag = report_flag(&flag_text, x, &limits, cmp);
    let kept = kept_flag(&flag_text, x, &limits, cmp);
    Ok(LabResult {
        t,
        test: r.test.to_owned(),
        x,
        cmp,
        reported: r.value.to_owned(),
        unit,
        range: printed,
        lo,
        hi,
        edge,
        flag,
        kept,
        panel: r.panel.to_owned(),
        lab: r.lab.to_owned(),
        loinc: r.loinc.to_owned(),
        unread,
    })
}

/// The numbers of a row as printed: its cells' (value and limits), with nothing but a unit or a flag after them (a
/// comment that starts with a number isn't one), and its range's (0.4.2's `_printed_numbers`)
pub fn printed_numbers(
    cells: &[&str],
    printed: &str,
    unit: &str,
    test: &str,
    n: &LabNames,
) -> Vec<String> {
    let mut out: Vec<String> = cells
        .iter()
        .filter_map(|cell| value_parts(cell))
        .filter(|p| p.rest.is_empty() || after_number(p.rest, unit, false, test, n).is_some())
        .map(|p| p.number.to_owned())
        .collect();
    let range = range_part(bare_range(printed), DecimalComma::Unknown).0;
    out.extend(numbers(&range).map(str::to_owned));
    out
}

/// What a comma is in a file of tabs or semicolons, from all its numbers: not known where they show neither or both
pub fn writes_decimal_commas<'a>(
    rows: impl Iterator<Item = RowIn<'a>>,
    n: &LabNames,
) -> DecimalComma {
    let (mut comma, mut point) = (false, false);
    for r in rows {
        for number in printed_numbers(&[r.value, r.low, r.high], r.range, r.unit, r.test, n) {
            match decimal_mark(&number) {
                Some(',') => comma = true,
                Some(_) => point = true,
                None => {}
            }
        }
    }
    match (comma, point) {
        (true, false) => DecimalComma::Yes,
        (false, true) => DecimalComma::No,
        _ => DecimalComma::Unknown,
    }
}

/// A cell that is a number with one mark, a bound before it or not: the digits before the mark, the mark, and how many
/// digits follow it
pub(crate) fn marked_number(cell: &str) -> Option<(&str, char, usize)> {
    let s = cell
        .trim_start_matches(is_space)
        .trim_start_matches(['<', '>', '≤', '≥', '='])
        .trim_start_matches(is_space);
    let s = s.strip_prefix('-').unwrap_or(s);
    let after = s.trim_start_matches(is_decimal);
    let whole = s.strip_suffix(after).filter(|w| !w.is_empty())?;
    let mut rest = after.chars();
    let mark = rest.next().filter(|c| matches!(c, ',' | '.'))?;
    let fraction = rest.as_str();
    let tail = fraction.trim_start_matches(is_decimal);
    let digits = fraction.strip_suffix(tail)?.chars().count();
    (digits > 0 && tail.chars().all(is_space)).then_some((whole, mark, digits))
}

/// What a comma is in a file of commas, from its quoted values: a decimal one where one of them can only be that ("4,5",
/// "0,500", as no thousands follow a 0) and none is written with a point
pub fn quoted_decimal_commas<'a>(values: impl Iterator<Item = &'a str>) -> DecimalComma {
    let (mut comma, mut point) = (false, false);
    for (whole, mark, digits) in values.filter_map(marked_number) {
        comma |= mark == ',' && (digits <= 2 || whole == "0");
        point |= mark == '.';
    }
    if comma && !point {
        DecimalComma::Yes
    } else {
        DecimalComma::No
    }
}

/// A header as it is compared with the known spellings
pub fn norm(header: &str) -> String {
    let mut out = String::new();
    let mut gap = false;
    for c in lower(header).chars() {
        let c = if c == 'µ' { 'u' } else { c };
        if c.is_ascii_digit() || c.is_ascii_lowercase() {
            if gap && !out.is_empty() {
                out.push(' ');
            }
            gap = false;
            out.push(c);
        } else {
            gap = true;
        }
    }
    out
}
