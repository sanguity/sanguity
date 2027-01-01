//! The FHIR importer

use super::load::detect;
use super::parse::parse;
use crate::import::{Flags, Importer};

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
