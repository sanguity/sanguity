//! Payments from a spreadsheet: one row a payment, columns for the date, who was paid and the amount, and more (0.4.2's
//! `payments_csv`).
//!
//! Files are read one after another. A file's rows are held while its signs are settled, which is decided for each
//! file as a whole; then its payments are kept and the rest given back.

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Rel, Stop};

const NAME: &str = "payments-csv";

/// A column a payments spreadsheet can have
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Col {
    Date,
    Payee,
    Amount,
    Refund,
    Direction,
    Account,
    Memo,
    Group,
    Hsa,
}

impl Col {
    const ALL: [Col; 9] = [
        Col::Date,
        Col::Payee,
        Col::Amount,
        Col::Refund,
        Col::Direction,
        Col::Account,
        Col::Memo,
        Col::Group,
        Col::Hsa,
    ];

    /// The name the column has in a mapping
    fn name(self) -> &'static str {
        ""
    }

    /// The column as a sentence names it
    pub(super) fn described(self) -> &'static str {
        ""
    }

    /// The headers that name the column, as compared
    fn spellings(self) -> &'static [&'static str] {
        &[]
    }
}

/// The column a header names: as it stands, else without its notes in brackets
fn field(_header: &str) -> Option<Col> {
    None
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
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

fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The files parse reads: those whose column names it knows
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

#[cfg(test)]
#[path = "../../../tests/unit/payments_csv.rs"]
mod tests;
