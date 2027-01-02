//! What the layouts of lab reports share: the trait each is, and the reading of one cell as a value, a unit or a range
//! (0.4.2's `pdf_layouts`)

use std::sync::LazyLock;

use pycompat::re::{Flags, Match, ReError, Regex};
use pycompat::text::{is_space, lower, strip};

use super::report::{self, Report};
use crate::import::{Budget, Refusal, Stop};
use crate::labs::names::LabNames;
use crate::labs::number::{DecimalComma, bound_at, number_at, spaces};
use crate::labs::ranges::range_part;

/// A line of a page that isn't blank, its end trimmed
pub type Line<'a> = &'a str;

/// One result of a table line, as printed
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Row<'a> {
    pub name: &'a str,
    pub value: &'a str,
    pub flag: &'a str,
    pub unit: &'a str,
    pub range: &'a str,
}

/// A table line's cells: what is between gaps of two spaces or more
pub fn cells(line: &str) -> Vec<&str> {
    let line = strip(line);
    let mut out = Vec::new();
    // where the cell began, where the run of spaces began, and how long it is
    let (mut from, mut gap, mut spaces) = (0, 0, 0_usize);
    for (at, c) in line.char_indices() {
        if is_space(c) {
            if spaces == 0 {
                gap = at;
            }
            spaces += 1;
        } else {
            if spaces > 1 {
                out.push(line.get(from..gap).unwrap_or_default());
                from = at;
            }
            spaces = 0;
        }
    }
    out.push(line.get(from..).unwrap_or_default());
    out
}

pub(in crate::import) type Pattern = LazyLock<Result<Regex, ReError>>;

pub(in crate::import) const PLAIN: Flags = Flags {
    ignore_case: false,
    ascii: false,
    multiline: false,
    dotall: false,
    verbose: false,
};
pub(super) const ANY_CASE: Flags = Flags {
    ignore_case: true,
    ..PLAIN
};
pub(super) const ASCII: Flags = Flags {
    ascii: true,
    ..PLAIN
};

/// A search given up, or a pattern not taken: the read is over its limits
fn over(_: ReError) -> Stop {
    Refusal::OverLimit.into()
}

pub(in crate::import) fn pattern(p: &'static Pattern) -> Result<&'static Regex, Stop> {
    p.as_ref().map_err(|&e| over(e))
}

pub(in crate::import) fn search<'t>(
    p: &'static Pattern,
    text: &'t str,
) -> Result<Option<Match<'t>>, Stop> {
    pattern(p)?.search(text).map_err(over)
}

pub(in crate::import) fn at_start<'t>(
    p: &'static Pattern,
    text: &'t str,
) -> Result<Option<Match<'t>>, Stop> {
    pattern(p)?.match_start(text).map_err(over)
}

pub(in crate::import) fn whole<'t>(
    p: &'static Pattern,
    text: &'t str,
) -> Result<Option<Match<'t>>, Stop> {
    pattern(p)?.fullmatch(text).map_err(over)
}

pub(in crate::import) fn all<'t>(
    p: &'static Pattern,
    text: &'t str,
) -> Result<Vec<Match<'t>>, Stop> {
    pattern(p)?.find_all(text).map_err(over)
}

/// The patterns a layout's reading of a page takes
pub struct Patterns {
    /// The results table's column headings; rows are read only below them, on each page
    pub(in crate::import) header: &'static Pattern,
    /// A line that ends the table on its page
    pub(in crate::import) end: &'static Pattern,
    /// Lines inside the table that are neither results nor panels
    pub(in crate::import) ignore: &'static [&'static Pattern],
    /// A panel heading: one cell that is wholly this
    pub(in crate::import) panel: &'static Pattern,
    /// The collection date: `date`, and where given `time`, `ampm` and `tz`
    pub(in crate::import) collected: &'static Pattern,
    pub(in crate::import) reported: &'static Pattern,
    pub(in crate::import) provider: &'static Pattern,
    pub(in crate::import) specimen: &'static Pattern,
}

/// One lab's report layout
pub trait Layout: Sync {
    /// The short id its records' keys have
    fn name(&self) -> &'static str;

    /// The lab, as shown on the results
    fn label(&self) -> &'static str;

    /// The source tag on its points and lab days
    fn source(&self) -> &'static str;

    fn patterns(&self) -> &'static Patterns;

    /// Whether the first page's lines are this lab's report
    fn known(&self, lines: &[Line]) -> Result<bool, Stop>;

    /// A table line, split where the text has a gap of two spaces or more; None for one that isn't a result here
    fn row<'a>(&self, cells: &[&'a str]) -> Result<Option<Row<'a>>, Stop>;

    /// The results of a report's pages, None for a page that couldn't be read
    fn rows(
        &self,
        pages: &[Option<String>],
        names: &LabNames,
        b: &mut Budget,
    ) -> Result<Report, Stop>
    where
        Self: Sized,
    {
        report::read(self, pages, names, None, b)
    }
}

/// Whether one of `lines` is the table's headings, and one of them names the lab
pub(super) fn headed(
    lines: &[Line],
    lab: &'static Pattern,
    header: &'static Pattern,
) -> Result<bool, Stop> {
    let mut named = false;
    for line in lines {
        if search(lab, line)?.is_some() {
            named = true;
            break;
        }
    }
    if !named {
        return Ok(false);
    }
    for line in lines {
        if at_start(header, line)?.is_some() {
            return Ok(true);
        }
    }
    Ok(false)
}

// ---------------------------------------------------------------- the pieces of a row

/// Text a lab prints where there is no result
const NOT_VALUES: [&str; 19] = [
    "see note",
    "see below",
    "see comment",
    "tnp",
    "dnr",
    "qns",
    "cancelled",
    "canceled",
    "pending",
    "not performed",
    "test not performed",
    "comment",
    "note",
    "not reported",
    "test not reported",
    "duplicate",
    "duplicate order",
    "specimen hemolyzed",
    "sample hemolyzed",
];
/// "2+", "1:40", "NON-REACTIVE", "Yellow"
static OTHER_VALUE: Pattern =
    LazyLock::new(|| Regex::new(r"\d+\+|1:\d+|[A-Za-z][A-Za-z ,'/-]{0,39}", PLAIN));
/// Cells or casts seen per microscope field, and such a count: "10-20"
static PER_FIELD: Pattern = LazyLock::new(|| Regex::new(r"/[HL]PF", ANY_CASE));
static FIELD_VALUE: Pattern = LazyLock::new(|| Regex::new(r"\d{1,3} ?- ?\d{1,3}", PLAIN));
static TEXT_VALUE: Pattern = LazyLock::new(|| Regex::new(r"[A-Za-z][A-Za-z ,'-]{0,39}", PLAIN));
static UNIT: Pattern = LazyLock::new(|| {
    Regex::new(
        r"/[HhLl][Pp][Ff]|[A-Za-z%µμ][A-Za-z0-9%µμ/.*^ ]*|[x×]?10\^?[Ee]?\d+/[A-Za-z]+",
        PLAIN,
    )
});
static UNIT_WORDS: Pattern = LazyLock::new(|| {
    Regex::new(
        r"(?i)fl|pg|sec|seconds|ratio|index|units?|copies|mm|cm|kg|lbs?|titer|cells|mosm|mIU|IU|U",
        PLAIN,
    )
});
static NOT_ESTABLISHED: Pattern =
    LazyLock::new(|| Regex::new(r"(?i)not estab(?:lished|\.)?", PLAIN));
/// A unit that may follow a range in one cell
static AFTER_RANGE: Pattern = LazyLock::new(|| Regex::new(r"[A-Za-z%µμ][^<>]*", PLAIN));

/// Whether a value is printed as a number, or a bound's, readable or not
pub(in crate::import) fn is_number(s: &str) -> bool {
    let s = strip(s);
    let after = bound_at(s, 0).unwrap_or(0);
    number_at(s, spaces(s, after)) == Some(s.len())
}

fn no_value(s: &str) -> bool {
    // no longer text lowers to one of them
    s.is_empty() || (s.len() <= 64 && NOT_VALUES.contains(&lower(s).as_str()))
}

/// A result value as printed: a number or a short text result
fn is_value(s: &str) -> Result<bool, Stop> {
    let s = strip(s);
    Ok(!no_value(s) && (is_number(s) || whole(&OTHER_VALUE, s)?.is_some()))
}

/// A count per microscope field: a value only with that unit, as it may be the range alone
fn is_field_value(s: &str, unit: &str) -> Result<bool, Stop> {
    Ok(whole(&PER_FIELD, strip(unit))?.is_some() && whole(&FIELD_VALUE, strip(s))?.is_some())
}

/// Whether the cells of a row hold a result: a value, or a count with its unit
pub(super) fn has_value(value: &str, unit: &str) -> Result<bool, Stop> {
    Ok(is_value(value)? || is_field_value(value, unit)?)
}

/// A short text result or reference: letters only
fn is_text_value(s: &str) -> Result<bool, Stop> {
    let s = strip(s);
    Ok(!no_value(s) && whole(&TEXT_VALUE, s)?.is_some())
}

/// A reference range as printed, the whole cell
pub(super) fn is_range(s: &str) -> Result<bool, Stop> {
    let s = strip(s);
    let (range, rest) = range_part(s, DecimalComma::Unknown);
    Ok((!range.is_empty() && rest.is_empty())
        || whole(&NOT_ESTABLISHED, s)?.is_some()
        || is_text_value(s)?)
}

/// A unit as printed. A word without a slash or % counts only when it is a known one.
pub(super) fn is_unit(s: &str) -> Result<bool, Stop> {
    let s = strip(s);
    if s.is_empty() || whole(&UNIT, s)?.is_none() {
        return Ok(false);
    }
    Ok(s.contains(['/', '%']) || whole(&UNIT_WORDS, s)?.is_some())
}

/// The range and the unit of one cell holding either or both, as parts of it; none where it is neither
pub(super) fn range_and_unit(s: &str) -> Result<Option<(&str, &str)>, Stop> {
    let s = strip(s);
    let (range, rest) = range_part(s, DecimalComma::Unknown);
    if !range.is_empty()
        && (rest.is_empty()
            || whole(&AFTER_RANGE, &rest)?.is_some()
            || whole(&PER_FIELD, &rest)?.is_some())
    {
        let from = s.len().saturating_sub(rest.len());
        let range = s.get(..range.len()).unwrap_or_default();
        return Ok(Some((range, s.get(from..).unwrap_or_default())));
    }
    if is_unit(s)? {
        return Ok(Some(("", s)));
    }
    if is_text_value(s)? || whole(&NOT_ESTABLISHED, s)?.is_some() {
        return Ok(Some((s, "")));
    }
    Ok(None)
}
