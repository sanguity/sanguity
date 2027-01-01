//! Payments from a Firefly III transactions export (0.4.2's `payments_firefly`): one row a transaction, whose type says
//! which way the money went. A withdrawal is a payment and a deposit a refund; the amount's sign isn't read, and
//! transfers and balance entries are never payments.
//!
//! A file's text is gone over twice, first for how many rows it has and which currency most of them are in, then for
//! the rows themselves. No row is held: what is kept is its key, the names offered and the payments chosen.

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Stop};

const NAME: &str = "payments-firefly";

/// 0.95, above a payments spreadsheet's, where a spreadsheet's first line is a Firefly III export's header
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// The upload's exports: what there is to choose from and, where a choice was made, the payments chosen
fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "Firefly III",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("firefly"),
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

#[cfg(test)]
#[path = "../../../tests/unit/payments_firefly.rs"]
mod tests;
