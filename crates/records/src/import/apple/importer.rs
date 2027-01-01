//! The Apple Health importer: the export.xml of an iPhone's "Export All Health Data", as a daily watch summary, with
//! the ECG recordings and the Health Records beside it

use super::files;
use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Stop};

pub const IMPORTER: Importer = Importer {
    name: "apple-health",
    label: "Apple Health (export.xml)",
    detect: files::detect,
    parse,
    reads: Some(files::reads),
    refusal: None,
    own: None,
    exports: Some(files::exports),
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

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}
