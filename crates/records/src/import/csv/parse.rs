//! The whole read. Not yet written.

use super::{detect, refusal};
use crate::import::{Ask, Budget, Files, Importer, Read, Stop};

pub const IMPORTER: Importer = Importer {
    name: "csv",
    label: "Lab results spreadsheet (CSV)",
    detect: detect::detect,
    parse,
    reads: Some(detect::reads),
    refusal: Some(refusal::refusal),
};

pub fn parse(_f: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}
