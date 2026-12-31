//! Whether an upload is lab spreadsheets. Not yet written.

use crate::import::{Ask, Budget, Files, Rel, Stop};

pub fn detect(_f: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// The spreadsheets parse reads
pub fn reads(_f: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

/// Whether a file is one of the upload's own, not what a computer leaves beside files (0.4.2's `_kept`)
pub fn kept(_rel: &str) -> bool {
    false
}

/// Whether the upload is spreadsheets alone, what a computer leaves beside files aside
pub fn only_spreadsheets(_f: &Files) -> bool {
    false
}
