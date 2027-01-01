//! The CareSpace importer

use crate::import::{Ask, Budget, Exports, Files, Flags, Importer, Read, Rel, Stop};

pub const IMPORTER: Importer = Importer {
    name: "carespace",
    label: "CareSpace / OncoEMR portal export",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: Some(exports),
    flags: Flags::NONE,
    brings: Some(&[
        "source",
        "upcoming",
        "problems",
        "milestones",
        "clinicWeights",
        "outOfPocket",
        "familyHistory",
    ]),
    kinds: None,
};

/// How sure: both JSON files, and more with a C-CDA beside them, above a C-CDA's own importer
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// What one export holds
fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The files parse reads: those of the one export it reads
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

/// Each export in the upload: its folder and its files
fn exports(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Exports, Stop> {
    Ok(Vec::new())
}
