//! Quest Diagnostics patient reports
//!
//! ```text
//! Test Name                     In Range    Out Of Range    Reference Range          Lab
//! COMPREHENSIVE METABOLIC PANEL
//!    GLUCOSE                    88                          65-99 mg/dL              AMD
//!    CREATININE                             1.32 H          0.50-1.05 mg/dL          AMD
//! ```
//!
//! The value sits in one of two columns with its flag after it; the reference range and the unit share one cell; the
//! last cell is the performing lab's code.

use std::sync::LazyLock;

use pycompat::re::Regex;
use pycompat::text::{is_space, lower};

use super::layout::{
    ANY_CASE, ASCII, Layout, Line, PLAIN, Pattern, Patterns, Row, has_value, headed,
    range_and_unit, whole,
};
use crate::import::Stop;

static LAB: Pattern = LazyLock::new(|| Regex::new(r"Quest Diagnostics", ANY_CASE));
static HEADER: Pattern = LazyLock::new(|| {
    Regex::new(
        r"^\s*Test Name\s+In Range\s+Out Of Range\s+Reference Range\s+Lab\s*$",
        PLAIN,
    )
});
static END: Pattern = LazyLock::new(|| Regex::new(r"^\s*Performing Sites?:", ANY_CASE));
static PAGE_OF: Pattern = LazyLock::new(|| Regex::new(r"^\s*Page \d+ of \d+\s*$", ANY_CASE));
/// The patient banner, where a page repeats it below the headings
static BANNER: Pattern = LazyLock::new(|| Regex::new(r"^\s*Patient:.*\bSpecimen:", ANY_CASE));
static PANEL: Pattern = LazyLock::new(|| Regex::new(r"[A-Z0-9][A-Za-z0-9 ,/()&+.%-]*", PLAIN));
static COLLECTED: Pattern = LazyLock::new(|| {
    Regex::new(
        r"Collected:\s*(?P<date>\d{2}/\d{2}/\d{4})(?:\s*/\s*(?P<time>\d{1,2}:\d{2})(?:\s*(?P<ampm>[AP]M)\b)?(?:\s*(?P<tz>[ECMP][SD]T)\b)?)?",
        ASCII,
    )
});
static REPORTED: Pattern = LazyLock::new(|| {
    Regex::new(
        r"Reported:\s*(?P<date>\d{2}/\d{2}/\d{4})(?:\s*/\s*(?P<time>\d{1,2}:\d{2})(?:\s*(?P<ampm>[AP]M)\b)?)?",
        ASCII,
    )
});
static PROVIDER: Pattern =
    LazyLock::new(|| Regex::new(r"Ordering Physician:\s*(\S.*?)(?:\s{2,}|$)", PLAIN));
static SPECIMEN: Pattern = LazyLock::new(|| Regex::new(r"Specimen:\s*([A-Z0-9-]{4,})", PLAIN));
static LAB_CODE: Pattern = LazyLock::new(|| Regex::new(r"[A-Z0-9]{2,4}", PLAIN));
// a flag is looked for only where a run of spaces starts (or after the value's first character), and the run is taken
// whole, so that a long run is gone over once
static VALUE_FLAG: Pattern = LazyLock::new(|| {
    Regex::new(
        r"(?P<value>.+?)(?:(?:(?<!\s)|(?<=\A.))\s++(?P<flag>HH|LL|H|L|AA|A))?",
        PLAIN,
    )
});

static PATTERNS: Patterns = Patterns {
    header: &HEADER,
    end: &END,
    ignore: &[&PAGE_OF, &BANNER],
    panel: &PANEL,
    collected: &COLLECTED,
    reported: &REPORTED,
    provider: &PROVIDER,
    specimen: &SPECIMEN,
};

/// A unit without the mark of a calculated value
fn measured(unit: &str) -> &str {
    let cut = unit.len().saturating_sub("(calc)".len());
    match unit.get(cut..) {
        Some(end) if lower(end) == "(calc)" => unit
            .get(..cut)
            .unwrap_or_default()
            .trim_end_matches(is_space),
        _ => unit,
    }
}

pub struct Quest;

impl Layout for Quest {
    fn name(&self) -> &'static str {
        "quest"
    }

    fn label(&self) -> &'static str {
        "Quest Diagnostics"
    }

    fn source(&self) -> &'static str {
        "Quest"
    }

    fn patterns(&self) -> &'static Patterns {
        &PATTERNS
    }

    fn known(&self, lines: &[Line]) -> Result<bool, Stop> {
        headed(lines, &LAB, &HEADER)
    }

    fn row<'a>(&self, cells: &[&'a str]) -> Result<Option<Row<'a>>, Stop> {
        let (name, mid, range, code) = match *cells {
            [name, mid, code] => (name, mid, None, code),
            [name, mid, range, code] => (name, mid, Some(range), code),
            _ => return Ok(None),
        };
        if whole(&LAB_CODE, code)?.is_none() {
            return Ok(None);
        }
        let Some(found) = whole(&VALUE_FLAG, mid)? else {
            return Ok(None);
        };
        let value = found.group(1).unwrap_or_default();
        let (range, unit) = match range {
            Some(cell) => match range_and_unit(cell)? {
                Some(both) => both,
                None => return Ok(None),
            },
            None => ("", ""),
        };
        if !has_value(value, unit)? {
            return Ok(None);
        }
        Ok(Some(Row {
            name,
            value,
            flag: found.group(2).unwrap_or_default(),
            unit: measured(unit),
            range,
        }))
    }
}
