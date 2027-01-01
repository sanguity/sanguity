//! The FHIR importer

use super::load::detect;
use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Stop};

pub const IMPORTER: Importer = Importer {
    name: "fhir",
    label: "FHIR records (Apple Health, Blue Button, patient portals)",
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
        "watch",
    ]),
    kinds: None,
};

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}
