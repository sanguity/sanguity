//! The Apple Health importer

use crate::import::{Ask, Budget, Exports, Files, Flags, Importer, Read, Rel, Stop};

pub const IMPORTER: Importer = Importer {
    name: "apple-health",
    label: "Apple Health (export.xml)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: Some(exports),
    flags: Flags {
        reads_cycle: true,
        ..Flags::NONE
    },
    brings: Some(&[
        "source",
        "upcoming",
        "problems",
        "milestones",
        "clinicWeights",
        "outOfPocket",
        "familyHistory",
        "watch",
    ]),
    kinds: None,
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

/// Each export in the upload: its folder and its files
fn exports(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Exports, Stop> {
    Ok(Vec::new())
}
