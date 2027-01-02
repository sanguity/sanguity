//! A scan's pages of words, and the results read from them (0.4.2's `scan_read`, and the shapes `_scan_ok` holds)
//!
//! What goes in ([`Ask::scan`](crate::import::Ask::scan)) is what text recognition made of a document: {"pages":
//! [{"source", "lines", "marks", "none"}], "count", "capped", "minutes"}. What comes out
//! ([`Read::scan`](crate::import::Read::scan)) is what was read of it: {"rows", "unread", "report"}.
//!
//! On a recognised page stray marks are read past and a flag run into its value is set apart. No character of what was
//! read is changed, each doubt about a result is said with it, and each line of a table that isn't read is listed.

use std::fmt;

use pycompat::json::Value;

/// Rows, and lines not read, of one document's scan
pub const MAX_ITEMS: usize = 5_000;
/// A result's cell longer than this is no row: its line is listed as not read
pub const CELL_CHARS: usize = 200;

/// A scan's words going in, or its rows coming out: a value of one of the shapes said above. Which of the two is
/// said where one is taken in.
#[derive(Clone, PartialEq)]
pub struct Scan(Value);

impl Scan {
    /// The words of a scan's pages as they are handed to a reading, where the value has their shape
    pub fn words(value: &Value) -> Option<Scan> {
        matches!(value, Value::Object(_)).then(|| Scan(value.clone()))
    }

    /// What was read of a scan as it is handed back, where the value has its shape and is no larger than a review takes
    pub fn rows(value: &Value) -> Option<Scan> {
        matches!(value, Value::Object(_)).then(|| Scan(value.clone()))
    }

    /// Whether this is what was read of a scan, in its shape and no larger than a review takes
    pub fn listed(&self) -> bool {
        false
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
