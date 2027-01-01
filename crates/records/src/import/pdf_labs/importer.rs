//! The lab report importer

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Rel, Stop};

pub const IMPORTER: Importer = Importer {
    name: "pdf-labs",
    label: "Lab report PDF (Quest, Labcorp)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags::NONE,
    brings: Some(&[]),
    kinds: Some(&["lab", "labitem", "document"]),
};

/// 0.0 where the upload isn't this importer's
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The files parse reads
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}
