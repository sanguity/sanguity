//! One report's pages read as results: the header above the table, then the table's lines

use std::sync::Arc;

use super::layout::Layout;
use crate::import::{Budget, Stop};
use crate::labs::names::LabNames;

/// What a report's header says of itself. Each text is shared by all that the header is said of, however long it is.
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Own {
    pub provider: Arc<str>,
    pub specimen: Arc<str>,
    pub reported: Arc<str>,
    pub status: Arc<str>,
}

/// One result, as printed, with when it was collected, its panel and its report's header
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Found {
    pub name: String,
    pub value: String,
    pub flag: String,
    pub unit: String,
    pub range: String,
    pub t: String,
    pub panel: String,
    pub own: Own,
}

/// What one file's pages gave
#[derive(Default)]
pub struct Report {
    pub results: Vec<Found>,
    /// The first ordering provider and specimen number the file gives
    pub provider: Arc<str>,
    pub specimen: Arc<str>,
    /// The lines of the table not read: how many, and the first few with their page and line
    pub unmatched: usize,
    pub quoted: Vec<(usize, usize, String)>,
    /// Results before any collection date
    pub undated: usize,
    pub unreadable: Vec<usize>,
    /// Pages with no table, and whether each may hold results
    pub untabled: Vec<(usize, bool)>,
}

/// The status a line of a report's header gives the report: the first it gives, but corrected or amended before all
pub fn status(_line: &str) -> Result<Option<&'static str>, Stop> {
    Ok(None)
}

pub(super) fn read(
    _lay: &dyn Layout,
    _pages: &[Option<String>],
    _names: &LabNames,
    _b: &mut Budget,
) -> Result<Report, Stop> {
    Ok(Report::default())
}
