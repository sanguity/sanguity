//! A number written with a decimal comma and no quote marks around it, which a file of commas splits over two cells
//! ("4,1" as 4 and 1): told by what the rest of the file's rows hold (0.4.2's `_Commas`).
//!
//! A cell is of any length, so each pattern is a scanner written by hand that goes over its text once.

use std::collections::HashSet;

use pycompat::text::{decimal, strip};

use super::header::{Rows, Table};
use crate::import::{Budget, Field, Stop};
use crate::labs::dates::date_parts;
use crate::labs::number::{DecimalComma, number_text};
use crate::labs::row::marked_number;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Split {
    /// The row is left out
    Sure,
    /// The row is read, and said
    Maybe,
}

/// What a table shows of its columns, for telling a split number
#[derive(Default)]
pub struct Commas<'t> {
    /// Each column read, in the order found
    columns: Vec<(Field, usize)>,
    /// How many names the header has
    width: usize,
    /// The place of the cell after the value; None for a file that isn't of commas
    next: Option<usize>,
    /// The field read from that cell
    named: Option<Field>,
    /// A comma ends every row, and is none of its values'
    ends: bool,
    /// Not every row may be a value split in two, its last cell blank
    sure: bool,
    /// The file writes 4.1, never 4,1
    points: bool,
    /// Columns without a name that hold something: as many cells a row may have
    unnamed: usize,
    /// The column after the value holds digits of its own
    digits: bool,
    /// What else that column holds ("mmol/L")
    words: HashSet<&'t str>,
    /// Bytes of the budget `words` holds
    held: usize,
}

/// A row of the table, or of its first `len` cells
#[derive(Clone, Copy)]
struct Line<'t> {
    rows: &'t Rows,
    row: usize,
    len: usize,
}

impl<'t> Line<'t> {
    fn new(rows: &'t Rows, row: usize) -> Line<'t> {
        let len = rows.cells(row);
        Line { rows, row, len }
    }

    fn get(&self, i: usize) -> Option<&'t str> {
        self.rows.cell(self.row, i).filter(|_| i < self.len)
    }

    /// Whether the cell at `i` is there and holds more than spaces
    fn filled(&self, i: usize) -> bool {
        self.get(i).is_some_and(|c| !strip(c).is_empty())
    }

    fn is_blank(&self) -> bool {
        !(0..self.len).any(|i| self.filled(i))
    }
}

/// Whether the value and the cell after it can be the two halves of a number
fn halves(value: Option<&str>, after: Option<&str>) -> bool {
    value
        .zip(after)
        .is_some_and(|(value, after)| is_whole(value) && is_after_comma(strip(after)))
}

/// What a set of texts that can take `capacity` of them takes: a power of two of places, no more than seven eighths of
/// them used, each a reference and a byte beside it, and a group of those bytes more
pub(super) fn map_bytes(capacity: usize) -> usize {
    if capacity == 0 {
        return 0;
    }
    let places = (capacity.saturating_mul(8) / 7).next_power_of_two();
    places
        .saturating_mul(size_of::<&str>() + 1)
        .saturating_add(16)
}

impl<'t> Commas<'t> {
    /// `rows`: the places in `t.rows` of the rows to go by, which are those the parse reads: none from a second table's
    /// header on, and none that names the columns again. A file of another delimiter has no split numbers.
    pub fn new(t: &'t Table, rows: &[usize], b: &mut Budget) -> Result<Commas<'t>, Stop> {
        let value = t.columns.get(&Field::Value);
        let Some(next) = value.filter(|_| t.header.delimiter == ',').map(|k| k + 1) else {
            return Ok(Commas::default());
        };
        let width = t.header.cells.len();
        let mut out = Commas {
            columns: t.columns.iter().map(|(&f, &k)| (f, k)).collect(),
            width,
            next: Some(next),
            named: t.columns.iter().find(|&(_, &k)| k == next).map(|(&f, _)| f),
            ..Commas::default()
        };
        let lines = || {
            rows.iter()
                .map(|&row| Line::new(&t.rows, row))
                .filter(|line| !line.is_blank())
        };
        let mut ends = None;
        for line in lines() {
            let ended = line.len > width && !line.filled(line.len - 1);
            ends = Some(ends.unwrap_or(true) && ended);
            out.sure |= !halves(line.get(next - 1), line.get(next));
        }
        out.ends = ends.unwrap_or(false);
        for mut line in lines() {
            if out.ends {
                line.len = line.len.saturating_sub(1);
            }
            out.points |= line
                .get(next - 1)
                .and_then(marked_number)
                .is_some_and(|(_, mark, _)| mark == '.');
            let after = line.get(next).map(strip).unwrap_or_default();
            if line.len <= width {
                // digits of its own, as a sample's number
                out.digits |= is_after_comma(after);
            } else if !halves(line.get(next - 1), line.get(next)) {
                // cells past the last name that no comma made: a column without one
                if let Some(last) = (width..line.len).rev().find(|&k| line.filled(k)) {
                    out.unnamed = out.unnamed.max(last + 1);
                }
            }
            if !after.is_empty() && !is_after_comma(after) && out.words.insert(after) {
                let bytes = map_bytes(out.words.capacity());
                b.hold(bytes.saturating_sub(out.held))?;
                out.held = out.held.max(bytes);
            }
        }
        Ok(out)
    }

    /// Gives back what [`Commas::new`] held
    pub fn release(self, b: &mut Budget) {
        b.release(self.held);
    }

    /// Whether the cells after the value, moved back by one as after a split value (or by none), can be what their
    /// columns hold
    fn fits(&self, cells: &[&str], next: usize, back: usize) -> bool {
        self.columns.iter().all(|&(field, k)| {
            let s = cells.get(k + back).map_or("", |c| strip(c));
            if k < next || s.is_empty() {
                return true;
            }
            match field {
                Field::Low | Field::High => number_text(s, DecimalComma::Unknown).is_some(),
                Field::Date => date_parts(s).is_some(),
                Field::Unit => {
                    s.contains(|c: char| c.is_ascii_alphabetic() || matches!(c, '%' | 'µ' | 'μ'))
                }
                _ => true,
            }
        })
    }

    /// Whether a row's value is the first half of a split one
    pub fn read(&self, cells: &[&str]) -> Option<Split> {
        let next = self.next?;
        let cells = match cells.split_last() {
            Some((_, rest)) if self.ends => rest,
            _ => cells,
        };
        let at = |k: usize| cells.get(k).copied();
        if !halves(at(next - 1), at(next)) {
            return None;
        }
        let after = strip(at(next)?);
        let longer = cells.len() > self.width;
        let then = at(next + 1).map_or("", strip);
        // what the other rows hold one column before
        let moved = self.words.contains(then);
        if self.named == Some(Field::Unit) {
            // no unit is a number, but "1", a ratio's
            if after != "1" || self.fits(cells, next, 1) && (longer || moved || is_unit_alone(then))
            {
                return Some(Split::Sure);
            }
            return (!self.points).then_some(Split::Maybe);
        }
        if !self.fits(cells, next, 1) || self.points && !three_digits(after) {
            return None;
        }
        if !(longer || moved) {
            let none = self.fits(cells, next, 0) && (self.sure || !self.ends);
            return (!none).then_some(Split::Maybe);
        }
        if moved {
            return Some(Split::Sure);
        }
        let limit = matches!(self.named, Some(Field::Low | Field::High));
        let past = cells.get(self.width..).unwrap_or_default();
        let maybe = cells.len() <= self.unnamed
            || self.digits && !limit
            || limit && past.iter().all(|c| strip(c).is_empty());
        Some(if maybe { Split::Maybe } else { Split::Sure })
    }
}

/// `\d{3}(?!\d)` at the start, `\d` being any script's
fn three_digits(s: &str) -> bool {
    let mut digits = s.chars().map(|c| decimal(c).is_some());
    digits.by_ref().take(3).filter(|&d| d).count() == 3 && digits.next() != Some(true)
}

/// What `\s` matches under `re.ASCII`
fn space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\n' | '\r' | '\u{b}' | '\u{c}')
}

/// What follows the bound `s` starts with: "<", "> OR =", "=<", "≥"
fn after_bound(s: &str) -> Option<&str> {
    let mut chars = s.chars();
    let first = chars.next()?;
    let rest = chars.as_str();
    let spaced = rest.trim_start_matches(space);
    match first {
        '<' | '>' => {
            let past_or = match spaced.get(..2) {
                Some(or) if or.eq_ignore_ascii_case("or") => {
                    spaced.get(2..)?.trim_start_matches(space)
                }
                _ => spaced,
            };
            Some(past_or.strip_prefix('=').unwrap_or(rest))
        }
        '=' => spaced.strip_prefix(['<', '>']),
        '≤' | '≥' => Some(rest),
        _ => None,
    }
}

/// 0.4.2's `_WHOLE`: a whole number, or a bound and one; public for its test
#[doc(hidden)]
pub fn is_whole(cell: &str) -> bool {
    let s = cell.trim_start_matches(space);
    let s = after_bound(s).unwrap_or(s).trim_start_matches(space);
    let s = s.strip_prefix(['-', '+']).unwrap_or(s);
    let tail = s.trim_start_matches(|c: char| c.is_ascii_digit());
    tail.len() < s.len() && tail.chars().all(space)
}

/// A letter, or a mark that a unit is written with after it
fn in_unit(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, 'µ' | 'μ' | '^' | '.')
}

/// What follows the "%" or the unit with a slash that `s` starts with
fn after_unit(s: &str) -> Option<&str> {
    if let Some(rest) = s.strip_prefix('%') {
        return Some(rest);
    }
    s.starts_with(|c: char| c.is_ascii_alphabetic() || matches!(c, 'µ' | 'μ'))
        .then_some(())?;
    let under = s.trim_start_matches(in_unit).strip_prefix('/')?;
    let rest = under.trim_start_matches(in_unit);
    (rest.len() < under.len()).then_some(rest)
}

/// Whether nothing but spaces and a "*" is left
fn closes(s: &str) -> bool {
    matches!(s.trim_start_matches(space), "" | "*")
}

/// Whether what is left is a flag or none, and the end
fn flag_closes(s: &str) -> bool {
    let word = s.trim_start_matches(space);
    let exact = ["HH", "LL", "H", "L"]
        .iter()
        .filter_map(|flag| word.strip_prefix(flag))
        .any(closes);
    let either = ["high", "low"].iter().any(|flag| {
        word.get(..flag.len())
            .is_some_and(|start| start.eq_ignore_ascii_case(flag))
            && word.get(flag.len()..).is_some_and(closes)
    });
    exact || either || closes(s)
}

/// 0.4.2's `_AFTER_COMMA`: what is left of "4,1", "18,1 H", "4,1 mmol/L", "1,250" or "1,234.5" past its comma (never
/// "2 h after a meal"); public for its test
#[doc(hidden)]
pub fn is_after_comma(cell: &str) -> bool {
    let tail = cell.trim_start_matches(|c: char| c.is_ascii_digit());
    let digits = cell.len() - tail.len();
    // "234.5"
    let fraction = tail
        .strip_prefix('.')
        .filter(|_| digits == 3)
        .and_then(|after| {
            let rest = after.trim_start_matches(|c: char| c.is_ascii_digit());
            (rest.len() < after.len()).then_some(rest)
        });
    let rest = match fraction {
        Some(rest) => rest,
        None if (1..=4).contains(&digits) => tail,
        None => return false,
    };
    after_unit(rest.trim_start_matches(space)).is_some_and(flag_closes) || flag_closes(rest)
}

/// 0.4.2's `_UNIT_ALONE`: "%", or a unit with a slash; public for its test
#[doc(hidden)]
pub fn is_unit_alone(cell: &str) -> bool {
    after_unit(cell) == Some("")
}
