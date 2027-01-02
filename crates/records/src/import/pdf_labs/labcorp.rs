//! Labcorp patient reports
//!
//! ```text
//! Tests                         Result     Flag     Units          Reference Interval     Lab
//! CBC With Differential/Platelet
//!   WBC                         7.2                 x10E3/uL       3.4-10.8               01
//!   RBC                         4.09       Low      x10E6/uL       4.14-5.80              01
//! ```
//!
//! Result, flag, units and reference interval are columns of their own, and any of the last three may be empty; the
//! last cell is the performing lab's number.

use std::sync::LazyLock;

use pycompat::re::Regex;

use super::layout::{
    ANY_CASE, ASCII, Layout, Line, PLAIN, Pattern, Patterns, Row, has_value, headed, is_range,
    is_unit, whole,
};
use crate::import::Stop;

static LAB: Pattern =
    LazyLock::new(|| Regex::new(r"\blabcorp\b|Laboratory Corporation of America", ANY_CASE));
static HEADER: Pattern = LazyLock::new(|| {
    Regex::new(
        r"^\s*Tests\s+Result\s+Flag\s+Units\s+Reference Interval\s+Lab\s*$",
        PLAIN,
    )
});
static END: Pattern = LazyLock::new(|| {
    Regex::new(
        r"^\s*(?:Performing Labs?|Lab\s+Performing Laboratory)\b",
        ANY_CASE,
    )
});
static PAGE_OF: Pattern = LazyLock::new(|| Regex::new(r"^\s*Page \d+ of \d+\s*$", ANY_CASE));
/// The patient banner, where a page repeats it below the headings
static BANNER: Pattern =
    LazyLock::new(|| Regex::new(r"^\s*Patient Name:.*\bSpecimen ID:", ANY_CASE));
static FINAL: Pattern = LazyLock::new(|| Regex::new(r"^\s*Final Report\s*$", ANY_CASE));
/// No colon: "Please Note:" isn't a panel
static PANEL: Pattern = LazyLock::new(|| Regex::new(r"[A-Z][A-Za-z0-9 ,/()&+.%-]*", PLAIN));
static COLLECTED: Pattern = LazyLock::new(|| {
    Regex::new(
        r"Date Collected:\s*(?P<date>\d{2}/\d{2}/\d{4})(?:.*?Time Collected:\s*(?P<time>\d{1,2}:\d{2})(?:\s*(?P<ampm>[AP]M)\b)?(?:\s*(?P<tz>[ECMP][SD]T)\b)?)?",
        ASCII,
    )
});
static REPORTED: Pattern =
    LazyLock::new(|| Regex::new(r"Date Reported:\s*(?P<date>\d{2}/\d{2}/\d{4})", ASCII));
static PROVIDER: Pattern =
    LazyLock::new(|| Regex::new(r"Ordering Physician:\s*(\S.*?)(?:\s{2,}|$)", PLAIN));
static SPECIMEN: Pattern = LazyLock::new(|| Regex::new(r"Specimen ID:\s*([0-9][0-9-]{5,})", PLAIN));
static LAB_CODE: Pattern = LazyLock::new(|| Regex::new(r"\d{2}|[A-Z]{2}", PLAIN));
static FLAG: Pattern = LazyLock::new(|| {
    Regex::new(
        r"(?:Critical |Panic )?(?:High|Low)|Abnormal|Critical|Alert|HH|LL|H|L|A",
        PLAIN,
    )
});

static PATTERNS: Patterns = Patterns {
    header: &HEADER,
    end: &END,
    ignore: &[&PAGE_OF, &BANNER, &FINAL],
    panel: &PANEL,
    collected: &COLLECTED,
    reported: &REPORTED,
    provider: &PROVIDER,
    specimen: &SPECIMEN,
};

pub struct Labcorp;

impl Layout for Labcorp {
    fn name(&self) -> &'static str {
        "labcorp"
    }

    fn label(&self) -> &'static str {
        "Labcorp"
    }

    fn source(&self) -> &'static str {
        "Labcorp"
    }

    fn patterns(&self) -> &'static Patterns {
        &PATTERNS
    }

    fn known(&self, lines: &[Line]) -> Result<bool, Stop> {
        headed(lines, &LAB, &HEADER)
    }

    fn row<'a>(&self, cells: &[&'a str]) -> Result<Option<Row<'a>>, Stop> {
        let [name, value, ref rest @ .., code] = *cells else {
            return Ok(None);
        };
        if whole(&LAB_CODE, code)?.is_none() {
            return Ok(None);
        }
        let (flag, rest) = match rest {
            [first, after @ ..] if whole(&FLAG, first)?.is_some() => (*first, after),
            _ => ("", rest),
        };
        let (unit, range) = match *rest {
            [] => ("", ""),
            [unit, range] if is_unit(unit)? && is_range(range)? => (unit, range),
            [one] if is_range(one)? => ("", one),
            [one] if is_unit(one)? => (one, ""),
            _ => return Ok(None),
        };
        if !has_value(value, unit)? {
            return Ok(None);
        }
        Ok(Some(Row {
            name,
            value,
            flag,
            unit,
            range,
        }))
    }
}
