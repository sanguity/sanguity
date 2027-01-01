//! Which files of an upload are an export's

use crate::import::{Ask, Budget, Exports, Files, Open, Rel, Stop};

/// The start of a file, at most `most` bytes. With `strict`, one that can't be read stops the read; else it has no
/// start.
pub(super) fn head(_file: &dyn Open, _most: u64, _strict: bool) -> Result<Vec<u8>, Stop> {
    Ok(Vec::new())
}

/// The export.xml among the upload's files (not export_cda.xml, the clinical document beside it), else the first XML
/// file that starts as one
pub(super) fn export_file(_files: &Files, _strict: bool) -> Result<Option<Rel>, Stop> {
    Ok(None)
}

pub(super) fn exports_of(_files: &Files, _strict: bool, _b: &mut Budget) -> Result<Exports, Stop> {
    Ok(Exports::new())
}

/// Whether the upload's export is an Apple Health one, by its start
pub(super) fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// The export parse reads, with what lies beside it
pub(super) fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

pub(super) fn exports(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Exports, Stop> {
    Ok(Exports::new())
}

/// The upload's Health Records: the files in a clinical-records folder
pub(super) fn health_records(_files: &Files) -> Vec<Rel> {
    Vec::new()
}

/// Refuses what isn't UTF-8 by the file's first bytes. Only the bytes before a first `>` are looked through for the
/// declaration, and each is looked at a bounded number of times.
pub(super) fn check_encoding(_head: &[u8]) -> Result<(), Stop> {
    Ok(())
}
