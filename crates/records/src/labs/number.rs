//! A value's number and comparator, as 0.4.2 reads them (`server/importers/common.py` and `csv_labs.py`). The scanners
//! are written by hand, as a cell may be 131,072 characters long, and each goes over a text a fixed number of times.

use pycompat::json::{Int, Value};
use std::fmt;

use pycompat::number::parse_float;
use pycompat::text::{decimal, is_space, strip};

/// How much of a text the scanners here and in `ranges` have gone over, counted so that a test can tell without a
/// clock that none reads it again from every place. The scanners count each character they look at; a single pass over
/// a text declares its length up front, so a slower step inside such a pass wouldn't show.
#[doc(hidden)]
pub mod steps {
    use std::cell::Cell;

    thread_local! {
        static TAKEN: Cell<u64> = const { Cell::new(0) };
    }

    /// The steps taken on this thread so far
    pub fn taken() -> u64 {
        TAKEN.get()
    }

    /// `n` characters or bytes gone over
    pub(crate) fn take(n: usize) {
        let n = u64::try_from(n).unwrap_or(u64::MAX);
        TAKEN.set(TAKEN.get().wrapping_add(n));
    }
}

/// Whether a comma is the decimal mark, where that is known
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DecimalComma {
    Yes,
    No,
    Unknown,
}

/// A number, and whether it prints as a whole one
#[derive(Clone, Copy, PartialEq)]
pub struct Number {
    pub value: f64,
    pub whole: bool,
}

/// The kind alone: the value is the file's
impl fmt::Debug for Number {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Number")
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Comparator {
    None,
    Below,
    AtMost,
    Above,
    AtLeast,
}

/// A number as Python holds it: a whole one is an int of any length
pub(crate) fn value_of(x: Number) -> Value {
    if x.whole {
        whole(x.value)
    } else {
        Value::Float(x.value)
    }
}

/// A whole number as Python holds it: an int of any length
pub(crate) fn whole(x: f64) -> Value {
    let digits = format!("{x:.0}");
    match digits.parse() {
        Ok(small) => Value::Int(Int::Small(small)),
        Err(_) => Value::Int(Int::Big(digits.into())),
    }
}

/// A value taken apart: what stands before its number, the number, and what follows
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct ValueParts<'a> {
    pub comparator: &'a str,
    pub number: &'a str,
    pub rest: &'a str,
    /// Nothing stands between the number and the rest
    pub touching: bool,
}

/// How long each part is, none of their text
impl fmt::Debug for ValueParts<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ValueParts")
            .field("comparator", &self.comparator.len())
            .field("number", &self.number.len())
            .field("rest", &self.rest.len())
            .field("touching", &self.touching)
            .finish()
    }
}

pub(crate) fn char_at(s: &str, i: usize) -> Option<char> {
    steps::take(1);
    s.get(i..)?.chars().next()
}

/// The place after the spaces at `i`
pub(crate) fn spaces(s: &str, mut i: usize) -> usize {
    while let Some(c) = char_at(s, i).filter(|c| is_space(*c)) {
        i += c.len_utf8();
    }
    i
}

/// The part of `s` from `a` to `b`, both places between characters
pub(crate) fn span(s: &str, a: usize, b: usize) -> &str {
    s.get(a..b).unwrap_or_default()
}

/// The end of the bound at `i` ("<", "> OR =", "=<", "≥"), the longest that is one
pub(crate) fn bound_at(s: &str, i: usize) -> Option<usize> {
    let c = char_at(s, i)?;
    let after = i + c.len_utf8();
    match c {
        '<' | '>' => {
            let mut k = spaces(s, after);
            if matches!(char_at(s, k), Some('o' | 'O'))
                && matches!(char_at(s, k + 1), Some('r' | 'R'))
            {
                k = spaces(s, k + 2);
            }
            Some(if char_at(s, k) == Some('=') {
                k + 1
            } else {
                after
            })
        }
        '=' => {
            let k = spaces(s, after);
            matches!(char_at(s, k), Some('<' | '>')).then_some(k + 1)
        }
        '≤' | '≥' => Some(after),
        _ => None,
    }
}

/// A mark that may group thousands and is no decimal mark
fn is_group_mark(c: char) -> bool {
    matches!(c, '\'' | '\u{a0}' | '\u{202f}')
}

/// Reads numbers at one place after another of a text, never going back over a long run it has read: the last run of
/// digits, the last chain of "1,234.5" and the last of "1'234'567" are kept, as a later place in one ends where it did.
struct Scan<'a> {
    s: &'a str,
    /// A run of digits: where it was read from, and its end
    digits: (usize, usize),
    /// Digits with points and commas between them: where they were read from, and their end
    chain: (usize, usize),
    /// Groups of three: the first mark, the end of the groups, and of the decimals after them
    groups: (usize, usize, usize),
}

impl<'a> Scan<'a> {
    fn new(s: &'a str) -> Self {
        Scan {
            s,
            digits: (0, 0),
            chain: (0, 0),
            groups: (0, 0, 0),
        }
    }

    fn is_digit(&self, i: usize) -> bool {
        steps::take(1);
        self.s.as_bytes().get(i).is_some_and(u8::is_ascii_digit)
    }

    /// The end of the ASCII digits at `i`, `i` for none
    fn digits_end(&mut self, i: usize) -> usize {
        let (from, to) = self.digits;
        if from <= i && i < to {
            return to;
        }
        let mut end = i;
        while self.is_digit(end) {
            end += 1;
        }
        self.digits = (i, end);
        end
    }

    /// The end of `[.,]\d+` at `i`
    fn decimals(&mut self, i: usize) -> Option<usize> {
        (matches!(char_at(self.s, i), Some('.' | ',')) && self.is_digit(i + 1))
            .then(|| self.digits_end(i + 1))
    }

    /// The end of the digits at `i`, with every `[.,]\d+` after them
    fn chain_end(&mut self, i: usize) -> usize {
        let (from, to) = self.chain;
        if from <= i && i < to {
            return to;
        }
        let mut end = self.digits_end(i);
        while let Some(after) = self.decimals(end) {
            end = after;
        }
        self.chain = (i, end);
        end
    }

    /// The end of the group of three digits at `i`, its mark before it
    fn group(&self, i: usize) -> Option<usize> {
        let mark = char_at(self.s, i).filter(|c| is_group_mark(*c))?;
        let d = i + mark.len_utf8();
        (self.is_digit(d) && self.is_digit(d + 1) && self.is_digit(d + 2)).then_some(d + 3)
    }

    /// The end of the groups of three at `i`, and of the decimals after them
    fn groups_end(&mut self, i: usize) -> Option<usize> {
        let (from, to, end) = self.groups;
        let first = self.group(i)?;
        if from <= i && i < to {
            return Some(end);
        }
        let mut to = first;
        while let Some(after) = self.group(to) {
            to = after;
        }
        let end = self.decimals(to).unwrap_or(to);
        self.groups = (i, to, end);
        Some(end)
    }

    /// Whether a number may end at `i`: `(?![.,'\u00a0\u202f]?\d)`, `\d` being any script's
    fn may_end(&self, i: usize) -> bool {
        let is_decimal = |c: Option<char>| c.is_some_and(|c| decimal(c).is_some());
        match char_at(self.s, i) {
            Some(c) if matches!(c, '.' | ',') || is_group_mark(c) => {
                !is_decimal(char_at(self.s, i + c.len_utf8()))
            }
            c => !is_decimal(c),
        }
    }

    /// The end of a number whose digits and marks end at `end`: with its exponent, or without it where a number can't
    /// end after that, as it can before the "e"
    fn with_exponent(&mut self, end: usize) -> Option<usize> {
        if matches!(char_at(self.s, end), Some('e' | 'E')) {
            let mut k = end + 1;
            if matches!(char_at(self.s, k), Some('+' | '-')) {
                k += 1;
            }
            let after = self.digits_end(k);
            if after > k {
                return Some(if self.may_end(after) { after } else { end });
            }
        }
        self.may_end(end).then_some(end)
    }

    /// The end of the number at `i`, as 0.4.2's `NUMBER` matches it
    fn number_at(&mut self, i: usize) -> Option<usize> {
        let j = i + usize::from(matches!(char_at(self.s, i), Some('+' | '-')));
        if self.is_digit(j) {
            let run = self.digits_end(j);
            // "1'234.5": up to three digits, then groups of three
            if run - j <= 3
                && let Some(end) = self.groups_end(run)
                && let Some(end) = self.with_exponent(end)
            {
                return Some(end);
            }
            let end = self.chain_end(j);
            return self.with_exponent(end);
        }
        let end = self.decimals(j)?;
        self.with_exponent(end)
    }
}

/// The end of the number at `i`
pub(crate) fn number_at(s: &str, i: usize) -> Option<usize> {
    Scan::new(s).number_at(i)
}

/// Every number in a text, one after another (0.4.2's `_NUMBERS.findall`)
pub fn numbers(s: &str) -> impl Iterator<Item = &str> {
    let mut scan = Scan::new(s);
    let mut at = 0;
    std::iter::from_fn(move || {
        while let Some(c) = char_at(s, at) {
            if let Some(end) = scan.number_at(at) {
                let found = span(s, at, end);
                at = end;
                return Some(found);
            }
            at += c.len_utf8();
        }
        None
    })
}

fn unsigned(s: &str) -> &str {
    s.strip_prefix(['+', '-']).unwrap_or(s)
}

/// `[1-9]\d{0,2}(SEP\d{3})+`, the whole text
fn grouped_by(s: &str, separator: char) -> bool {
    steps::take(s.len());
    let mut groups = s.split(separator);
    let digits = |g: &str| g.bytes().all(|b| b.is_ascii_digit());
    let first = groups.next().unwrap_or_default();
    let starts = (1..=3).contains(&first.len()) && !first.starts_with('0') && digits(first);
    let mut rest = groups.peekable();
    starts && rest.peek().is_some() && rest.all(|g| g.len() == 3 && digits(g))
}

/// Whether a number is written in thousands, or can be: "1,250", "1.250.000" (0.4.2's `_GROUPED`)
pub fn grouped(s: &str) -> bool {
    grouped_by(s, ',') || grouped_by(s, '.')
}

/// Whether a cleaned text is `[-+]?[\d.,]*\d(?:[eE][-+]?\d+)?`, which 0.4.2's other form is a part of
fn is_shaped(s: &str) -> bool {
    steps::take(s.len());
    let s = unsigned(s);
    let (mantissa, exponent) = match s.split_once(['e', 'E']) {
        Some((m, e)) => (m, Some(unsigned(e))),
        None => (s, None),
    };
    mantissa.ends_with(|c: char| c.is_ascii_digit())
        && mantissa
            .bytes()
            .all(|b| b.is_ascii_digit() || b == b'.' || b == b',')
        && exponent.is_none_or(|e| !e.is_empty() && e.bytes().all(|b| b.is_ascii_digit()))
}

/// Python's `float()` of a number with at most one point, of any length. It is written again with one digit before the
/// point, as [`parse_float`] reads no text over 10,000 characters and Rust's own parse stops counting a long exponent.
fn float(s: &str) -> Option<f64> {
    /// Past any float either way, and far enough from where Rust stops counting
    const FAR: i64 = 100_000;
    steps::take(s.len());
    if s.len() <= 300 {
        return parse_float(s);
    }
    let sign = if s.starts_with('-') { "-" } else { "" };
    let (mantissa, exponent) = s.split_once(['e', 'E']).unwrap_or((s, "0"));
    let mantissa = unsigned(mantissa);
    let (before, after) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    let digits = [before, after].concat();
    let significant = digits.trim_start_matches('0');
    let Some(first) = significant.get(..1) else {
        return parse_float(&format!("{sign}0.0"));
    };
    let power = unsigned(exponent).bytes().fold(0_i64, |n, b| {
        (n * 10 + i64::from(b.wrapping_sub(b'0'))).min(i64::MAX / 100)
    });
    let power = if exponent.starts_with('-') {
        -power
    } else {
        power
    };
    let zeros = i64::try_from(digits.len() - significant.len()).ok()?;
    let point = i64::try_from(before.len()).ok()? - zeros - 1;
    let power = point.saturating_add(power).clamp(-FAR, FAR);
    let rest = significant.get(1..).unwrap_or_default();
    format!("{sign}{first}.{rest}e{power}").parse().ok()
}

/// A number as printed, as 0.4.2's `number_text` reads it: "4.5", "1,234.5", "1.234,5", "4,5", "1'234", "1.2E-3"; none
/// where it isn't one number, or where `c` leaves what a comma or a point is in it open
pub fn number_text(s: &str, c: DecimalComma) -> Option<Number> {
    steps::take(s.len());
    let cleaned: String = strip(s).chars().filter(|c| !is_group_mark(*c)).collect();
    if !is_shaped(&cleaned) {
        return None;
    }
    let commas = cleaned.matches(',').count();
    let points = cleaned.matches('.').count();
    steps::take(2 * cleaned.len());
    let plain = if commas > 0 && points > 0 {
        // the last one is the decimal mark, the other is in thousands
        let (point, separator) = if cleaned.rfind('.') > cleaned.rfind(',') {
            ('.', ',')
        } else {
            (',', '.')
        };
        let (whole, fraction) = cleaned.rsplit_once(point)?;
        if !grouped_by(unsigned(whole), separator) {
            return None;
        }
        format!("{}.{fraction}", whole.replace(separator, ""))
    } else if commas > 0 {
        let thousands = grouped_by(unsigned(&cleaned), ',');
        // "0,500": a comma before three digits, though no thousands follow a 0
        let three = || {
            unsigned(&cleaned).split_once(',').is_some_and(|(a, b)| {
                !a.is_empty()
                    && b.len() == 3
                    && a.bytes().chain(b.bytes()).all(|d| d.is_ascii_digit())
            })
        };
        if c == DecimalComma::No && (thousands || three()) {
            if !thousands {
                return None;
            }
            cleaned.replace(',', "")
        } else if (thousands && c == DecimalComma::Unknown) || commas != 1 {
            return None;
        } else {
            cleaned.replace(',', ".")
        }
    } else if points > 1 {
        if c != DecimalComma::Yes || !grouped_by(unsigned(&cleaned), '.') {
            return None;
        }
        cleaned.replace('.', "")
    } else {
        cleaned
    };
    let value = float(&plain).filter(|x| x.is_finite())?;
    let whole = value.fract() == 0.0 && !plain.contains(['.', 'e', 'E']);
    // Python's int() of -0.0 has no sign
    let value = if whole && value == 0.0 { 0.0 } else { value };
    Some(Number { value, whole })
}

/// The bound a value is given as, "<15", "≤ 0.5", "> OR = 60" (0.4.2's `comparator`)
pub fn comparator(s: &str) -> Comparator {
    let i = spaces(s, 0);
    let Some(end) = bound_at(s, i) else {
        return Comparator::None;
    };
    let bound = span(s, i, end);
    let below = bound.contains(['<', '≤']);
    match (below, bound.contains(['=', '≤', '≥'])) {
        (true, false) => Comparator::Below,
        (true, true) => Comparator::AtMost,
        (false, false) => Comparator::Above,
        (false, true) => Comparator::AtLeast,
    }
}

/// The bound a value starts with as it is printed, "<" or "> OR ="; "" where it starts with none
pub(crate) fn bound_said(s: &str) -> &str {
    let i = spaces(s, 0);
    bound_at(s, i).map_or("", |end| span(s, i, end))
}

/// A value taken apart, where it starts with a number or a bound and a number (0.4.2's `_VALUE_RE`)
pub fn value_parts(s: &str) -> Option<ValueParts<'_>> {
    let mut start = spaces(s, 0);
    let mut comparator = "";
    if let Some(end) = bound_at(s, start) {
        comparator = span(s, start, end);
        start = spaces(s, end);
    }
    let end = number_at(s, start)?;
    let after = spaces(s, end);
    let mut rest = span(s, after, s.len());
    steps::take(rest.len());
    // `(.*)$`: the rest is of one line, the end of line that closes the text aside
    if let Some((line, more)) = rest.split_once('\n') {
        if !more.is_empty() {
            return None;
        }
        rest = line;
    }
    Some(ValueParts {
        comparator,
        number: span(s, start, end),
        rest,
        touching: after == end,
    })
}

/// The decimal mark a printed number shows, if it does (0.4.2's `_decimal_mark`)
pub fn decimal_mark(printed: &str) -> Option<char> {
    steps::take(2 * printed.len());
    let s: String = printed
        .chars()
        .filter(|c| !matches!(c, '-' | '+') && !is_group_mark(*c))
        .collect();
    if s.contains(['e', 'E']) {
        return None;
    }
    let mut marks = s.chars().filter(|c| matches!(c, ',' | '.'));
    let first = marks.next()?;
    let (mut last, mut count, mut mixed) = (first, 1, false);
    for mark in marks {
        mixed |= mark != first;
        last = mark;
        count += 1;
    }
    if mixed {
        Some(last)
    } else if count > 1 {
        // "1,250,000": the other one is the decimal mark
        grouped(&s).then_some(if first == ',' { '.' } else { ',' })
    } else {
        (!grouped(&s)).then_some(first)
    }
}
