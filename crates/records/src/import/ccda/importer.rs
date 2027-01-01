//! The C-CDA importer

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Stop};

pub const IMPORTER: Importer = Importer {
    name: "ccda",
    label: "C-CDA health summary (XML)",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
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

/// 0.0 where the upload isn't this importer's
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}
