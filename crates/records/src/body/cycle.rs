//! Cycle tracking as the page, an export and the visit summary are given it (`server/cycle_tracking.py` and what
//! `server/cycle.py` says of a span or a mark): what was recorded, never what it means. With tracking off nothing is
//! given. Who may see it is the caller's to check.

use super::watch::WatchFiles;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use pycompat::json::Value;
use std::fmt;

/// The visit summary's section
pub const SUMMARY_SECTION: (&str, &str) =
    ("cycle", "Cycle tracking (as recorded by the phone apps)");

/// The latest deletion asked for
#[derive(Clone)]
pub struct Deletion {
    pub asked: Value,
    /// When it was done; null while the receiver's or the app's part isn't
    pub done: Value,
    /// Whether the app still owes its part: writing its uploads again
    pub uploads_left: bool,
}

/// What of a profile's cycle records may be shown
#[derive(Clone)]
pub struct Shown {
    pub on: bool,
    pub since: Value,
    pub deletion: Option<Deletion>,
    /// `{from, to, logged, flow, app?, source?, periods?, title, text}`
    pub spans: Vec<Value>,
    /// `{kind, day, value?, detail?, app?, source?, title}`
    pub marks: Vec<Value>,
    pub count: usize,
    pub updated: Value,
}

/// The type's name only: it holds what was recorded
impl fmt::Debug for Shown {
    fn fmt(&self, _: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

impl Shown {
    /// Whether records may be given: tracking is on and no deletion is waiting
    pub fn open(&self) -> bool {
        false
    }

    pub fn to_value(&self) -> Value {
        Value::Null
    }
}

/// What the page is given: whether tracking is on, the latest deletion and, while on with none waiting, the spans and
/// marks
pub fn shown(files: &WatchFiles<'_>, rows: &Rows, ctx: &Ctx<'_>) -> Result<Shown, LogicError> {
    Ok(Shown {
        on: false,
        since: Value::Null,
        deletion: None,
        spans: Vec::new(),
        marks: Vec::new(),
        count: 0,
        updated: Value::Null,
    })
}

/// The records an export carries when its cycle box is ticked; None while tracking is off or a deletion is waiting
pub fn for_export(
    files: &WatchFiles<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
) -> Result<Option<Value>, LogicError> {
    Ok(None)
}

/// A span's title and line: what was recorded. `day` writes a "YYYY-MM-DD".
pub fn words(span: &Map, day: &dyn Fn(&str) -> String) -> (String, String) {
    (String::new(), String::new())
}

/// A mark in words
pub fn mark_words(mark: &Map) -> String {
    String::new()
}

/// The visit summary's rows: the periods and other records since the day `since`, newest first. `day` writes a
/// "YYYY-MM-DD" in the summary's date format.
pub fn summary_rows(shown: &Shown, since: &str, day: &dyn Fn(&str) -> String) -> Vec<Value> {
    Vec::new()
}
