//! Payments from QIF files

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Stop};

pub const IMPORTER: Importer = Importer {
    name: "payments-qif",
    label: "QIF",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("qif"),
        remembers: Some(&["categories", "words"]),
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

/// 0.0 where the upload isn't this importer's
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}
