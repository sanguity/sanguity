//! Reference ranges and flags, as 0.4.2 reads them (`server/importers/common.py` and `csv_labs.py`).

use std::fmt;

use pycompat::text::{is_word, join_words, lower, strip};

use super::number::{
    Comparator, DecimalComma, Number, bound_at, char_at, number_at, number_text, spaces, span,
    steps,
};

/// Whether the limit itself is outside the range
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Edge {
    None,
    Below,
    Above,
}

impl Edge {
    /// As written beside a limit: "<", ">" or ""
    pub fn sign(self) -> &'static str {
        match self {
            Edge::None => "",
            Edge::Below => "<",
            Edge::Above => ">",
        }
    }
}

#[derive(Clone, Copy, PartialEq)]
pub struct Bounds {
    pub lo: Option<Number>,
    pub hi: Option<Number>,
    pub edge: Edge,
}

/// Which limits there are, and neither's value
impl fmt::Debug for Bounds {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Bounds")
            .field("lo", &self.lo.is_some())
            .field("hi", &self.hi.is_some())
            .field("edge", &self.edge)
            .finish()
    }
}

/// A range without the brackets around all of it: "(0-4)", "[0-4]"
pub fn bare_range(s: &str) -> &str {
    steps::take(2 * s.len());
    for (open, close) in [('(', ')'), ('[', ']')] {
        if let Some(inside) = s.strip_prefix(open).and_then(|s| s.strip_suffix(close))
            && !inside.contains(['(', ')', '[', ']'])
        {
            return strip(inside);
        }
    }
    s
}

/// The end of a word of a range at `i`, in either case; "s" may be the long one, which `re` takes for it
fn word_at(s: &str, mut i: usize, word: &str) -> Option<usize> {
    for wanted in word.chars() {
        let c = char_at(s, i)?;
        if !(c.eq_ignore_ascii_case(&wanted) || wanted == 's' && c == 'ſ') {
            return None;
        }
        i += c.len_utf8();
    }
    Some(i)
}

/// The end of words with spaces between them
fn words_at(s: &str, mut i: usize, words: &[&str]) -> Option<usize> {
    for (n, word) in words.iter().enumerate() {
        if n > 0 {
            let next = spaces(s, i);
            if next == i {
                return None;
            }
            i = next;
        }
        i = word_at(s, i, word)?;
    }
    Some(i)
}

/// The end of what stands between the two numbers of a range: a dash, two points or "to"
fn between_at(s: &str, i: usize) -> Option<usize> {
    match char_at(s, i)? {
        c @ ('-' | '–' | '—') => Some(i + c.len_utf8()),
        '.' => (char_at(s, i + 1) == Some('.')).then_some(i + 2),
        _ => word_at(s, i, "to").filter(|end| !char_at(s, *end).is_some_and(is_word)),
    }
}

/// Each way a one-sided limit is said in words: the words, whether it is a high, and whether it leaves its edge out. A
/// longer way stands before the one it starts with.
const LIMITS: [(&[&str], bool, bool); 11] = [
    (&["less", "than", "or", "equal", "to"], true, false),
    (&["up", "to"], true, false),
    (&["greater", "than", "or", "equal", "to"], false, false),
    (&["more", "than", "or", "equal", "to"], false, false),
    (&["less", "than"], true, true),
    (&["under"], true, true),
    (&["below"], true, true),
    (&["greater", "than"], false, true),
    (&["more", "than"], false, true),
    (&["over"], false, true),
    (&["above"], false, true),
];

/// What a range starts with, and where it ends; 0 for none
struct Found {
    lo: Option<Number>,
    hi: Option<Number>,
    edge: Edge,
    end: usize,
}

impl Found {
    /// A range printed up to `end`, its numbers not read
    fn unread(end: usize) -> Found {
        Found {
            lo: None,
            hi: None,
            edge: Edge::None,
            end,
        }
    }
}

/// "3.5 - 5.1" at the start of `t`
fn two_sided(t: &str, c: DecimalComma) -> Option<Found> {
    let start = spaces(t, 0);
    let low_end = number_at(t, start)?;
    let next = spaces(t, between_at(t, spaces(t, low_end))?);
    let end = number_at(t, next)?;
    let lo = number_text(span(t, start, low_end), c);
    let hi = number_text(span(t, next, end), c);
    Some(match (lo, hi) {
        (Some(a), Some(b)) if a.value <= b.value => Found {
            lo,
            hi,
            edge: Edge::None,
            end,
        },
        _ => Found::unread(end),
    })
}

/// "<=5", "up to 5", "over 60" at the start of `t`
fn one_sided(t: &str, c: DecimalComma) -> Option<Found> {
    let start = spaces(t, 0);
    let (after, high, out) = if let Some(end) = bound_at(t, start) {
        let bound = span(t, start, end);
        let high = bound.contains(['<', '≤']);
        (end, high, !bound.contains(['=', '≤', '≥']))
    } else {
        LIMITS
            .iter()
            .find_map(|(words, high, out)| Some((words_at(t, start, words)?, *high, *out)))?
    };
    let number = spaces(t, after);
    let end = number_at(t, number)?;
    let Some(x) = number_text(span(t, number, end), c) else {
        return Some(Found::unread(end));
    };
    Some(Found {
        lo: (!high).then_some(x),
        hi: high.then_some(x),
        edge: match (out, high) {
            (false, _) => Edge::None,
            (true, true) => Edge::Below,
            (true, false) => Edge::Above,
        },
        end,
    })
}

/// 0.4.2's `_range_at`
fn range_at(t: &str, c: DecimalComma) -> Found {
    two_sided(t, c)
        .or_else(|| one_sided(t, c))
        .unwrap_or_else(|| Found::unread(0))
}

/// The range a text starts with, as printed, and what follows it (0.4.2's `range_part`)
pub fn range_part(s: &str, c: DecimalComma) -> (String, String) {
    steps::take(3 * s.len());
    let t = strip(s);
    let end = range_at(t, c).end;
    (
        strip(span(t, 0, end)).to_owned(),
        strip(span(t, end, t.len())).to_owned(),
    )
}

/// A range's limits, and its edge: [`Edge::Below`] where a high leaves its own out, [`Edge::Above`] where a low does
pub fn range_text(s: &str, c: DecimalComma) -> (Option<Number>, Option<Number>, Edge) {
    let found = range_at(s, c);
    (found.lo, found.hi, found.edge)
}

/// Whether a one-sided range as printed leaves its limit out, where `lo` or `hi` is that limit (0.4.2's `range_edge`)
pub fn range_edge(s: &str, lo: Option<Number>, hi: Option<Number>, c: DecimalComma) -> Edge {
    if lo.is_none() == hi.is_none() {
        return Edge::None;
    }
    let found = range_at(s, c);
    let same = |a: Option<Number>, b: Option<Number>| a.map(|n| n.value) == b.map(|n| n.value);
    match found.edge {
        Edge::Below if same(found.hi, hi) => Edge::Below,
        Edge::Above if same(found.lo, lo) => Edge::Above,
        _ => Edge::None,
    }
}

/// A printed flag as the rules spell it: "H*" is "h", "Critical-High" "critical high", "A/H" "a h"
pub fn flag_word(s: &str) -> String {
    steps::take(3 * s.len());
    let kept: String = lower(s)
        .chars()
        .map(|c| match c {
            '0'..='9' | 'a'..='z' | '<' | '>' => c,
            _ => ' ',
        })
        .collect();
    join_words(&kept)
}

/// Which way a flag says, "H" or "L"
pub(crate) fn way(word: &str) -> Option<&'static str> {
    match word {
        "h" | "hh" | "hu" | ">" | "hi" | "high" | "a h" | "a>" | "above" | "above high normal"
        | "critical high" | "panic high" | "significantly high" | "off scale high" => Some("H"),
        "l" | "ll" | "lu" | "<" | "lo" | "low" | "a<" | "below" | "below low normal"
        | "critical low" | "panic low" | "significantly low" | "off scale low" => Some("L"),
        _ => None,
    }
}

/// Whether a flag marks a result abnormal without saying which way
fn says_no_way(word: &str) -> bool {
    matches!(
        word,
        "a" | "aa"
            | "abn"
            | "abnormal"
            | "critical"
            | "critical abnormal"
            | "panic"
            | "alert"
            | "y"
            | "yes"
            | "true"
    )
}

fn says_critical(word: &str) -> bool {
    matches!(
        word,
        "hh" | "critical high"
            | "panic high"
            | "ll"
            | "critical low"
            | "panic low"
            | "aa"
            | "critical"
            | "critical abnormal"
            | "panic"
    )
}

/// Whether a printed flag says its result is critical, which way or no way (`flag_code`'s "HH", "LL" and "AA")
pub(crate) fn flagged_critical(printed: &str) -> bool {
    let word = flag_word(printed);
    (way(&word).is_some() || says_no_way(&word)) && says_critical(&word)
}

/// Whether the rules read a flag as printed: one that says which way, no way or neither
pub fn flag_known(w: &str) -> bool {
    let word = flag_word(w);
    way(&word).is_some()
        || says_no_way(&word)
        || matches!(word.as_str(), "" | "n" | "normal" | "no" | "false")
}

/// `[(\[*]*[A-Za-z][A-Za-z -]*[)\]*]*`, the whole text
fn is_printed_flag(s: &str) -> bool {
    steps::take(3 * s.len());
    let s = s.trim_start_matches(['(', '[', '*']);
    let s = s.trim_end_matches([')', ']', '*']);
    s.starts_with(|c: char| c.is_ascii_alphabetic())
        && s.chars()
            .all(|c| c.is_ascii_alphabetic() || c == ' ' || c == '-')
}

/// The words where they are a flag written after a value: plain letters, and no "yes", "no", "HU" or "LU", which are
/// one only in a flag's own column (0.4.2's `_flag_words`)
pub fn flag_words(words: &[&str]) -> Option<String> {
    let said = words.join(" ");
    let word = flag_word(&said);
    let not_here = matches!(
        word.as_str(),
        "y" | "yes" | "true" | "no" | "false" | "hu" | "lu"
    );
    (is_printed_flag(&said) && flag_known(&said) && !not_here).then_some(said)
}

/// The flag a range alone gives a value (0.4.2's `range_flag`)
pub(crate) fn range_flag(x: Option<Number>, b: &Bounds, c: Comparator) -> &'static str {
    let Some(x) = x.map(|n| n.value) else {
        return "";
    };
    let below = matches!(c, Comparator::Below | Comparator::AtMost);
    let above = matches!(c, Comparator::Above | Comparator::AtLeast);
    if let Some(hi) = b.hi.map(|n| n.value)
        && !below
        && (if c == Comparator::Above || b.edge == Edge::Below {
            x >= hi
        } else {
            x > hi
        })
    {
        return "H";
    }
    if let Some(lo) = b.lo.map(|n| n.value)
        && !above
        && (if c == Comparator::Below || b.edge == Edge::Above {
            x <= lo
        } else {
            x < lo
        })
    {
        return "L";
    }
    ""
}

/// The flag of a result's event: what the report says of which way, else what the range says, else "A" where the
/// report marks it abnormal
pub fn report_flag(said: &str, x: Option<Number>, b: &Bounds, c: Comparator) -> String {
    report_flag_of(&[said], x, b, c)
}

/// [`report_flag`] of a report that says several things of one result, such as its interpretation codes: the first
/// that says which way, else what the range says, else "A" where one marks it abnormal
pub fn report_flag_of(said: &[&str], x: Option<Number>, b: &Bounds, c: Comparator) -> String {
    let words: Vec<_> = said.iter().map(|said| flag_word(said)).collect();
    let flag =
        words
            .iter()
            .find_map(|word| way(word))
            .unwrap_or_else(|| match range_flag(x, b, c) {
                "" if words.iter().any(|word| says_no_way(word)) => "A",
                ranged => ranged,
            });
    flag.to_owned()
}

/// The flag kept for a result's row and point: [`report_flag`]'s, twice where the report itself says critical
pub fn kept_flag(said: &str, x: Option<Number>, b: &Bounds, c: Comparator) -> String {
    kept_flag_of(&[said], x, b, c)
}

/// [`kept_flag`] of several things said of one result: twice where one of them says critical and no other way
pub fn kept_flag_of(said: &[&str], x: Option<Number>, b: &Bounds, c: Comparator) -> String {
    still_critical(&report_flag_of(said, x, b, c), said)
}

/// A flag as kept beside what was printed of it: twice where one of those says critical and no other way (0.4.2's
/// `still_critical`)
pub(crate) fn still_critical(flag: &str, said: &[&str]) -> String {
    let critical = said.iter().any(|said| {
        let word = flag_word(said);
        says_critical(&word) && (flag == "A" || way(&word).is_none_or(|way| way == flag))
    });
    flag.repeat(if critical { 2 } else { 1 })
}

/// What HL7's interpretation codes for positive and detected say, as the text of a result with no value of its own;
/// "" for other codes. Never a flag.
pub fn interpretation_text(codes: &[&str]) -> &'static str {
    codes
        .iter()
        .find_map(|code| match lower(strip(code)).as_str() {
            "pos" => Some("Positive"),
            "det" => Some("Detected"),
            _ => None,
        })
        .unwrap_or_default()
}
