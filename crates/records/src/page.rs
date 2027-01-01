//! The records as the page is given them

use crate::assemble::Assembled;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::rows::Rows;

impl Assembled {
    /// What the page is given: a lab result is listed only under its lab day, and of the records' details only those
    /// whose rows it reads without one opened. Made when first asked for.
    pub fn page(&self) -> &[u8] {
        &[]
    }

    /// The whole records as JSON, with every record's details
    pub fn whole(&self) -> Vec<u8> {
        Vec::new()
    }

    /// One record's details as JSON, if it has any
    pub fn details(&self, _event: i64) -> Option<String> {
        None
    }
}

/// What the page is given where nothing is imported: the journal's entries, and the watch's days where `watch` says
/// there are files of them. None where there is neither.
pub fn journal_only(
    _rows: &Rows,
    _ctx: &Ctx<'_>,
    _watch: bool,
) -> Result<Option<Vec<u8>>, LogicError> {
    Ok(None)
}
