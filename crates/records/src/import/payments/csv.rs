//! Payments from a spreadsheet

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Rel, Stop};

pub const IMPORTER: Importer = Importer {
    name: "payments-csv",
    label: "Payments spreadsheet (CSV)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        asks_dates: true,
        money_out: true,
        chooses: Some("csv"),
        all_first: true,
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

/// The files parse reads
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}
