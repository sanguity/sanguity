//! Claims from a spreadsheet: one row a claim or a line of one, columns for the date of service, the provider, the
//! amount billed, what the plan paid and what is owed, and more (0.4.2's `claims_csv`).
//!
//! Rows that share a claim number are one claim. Files are read one after another and a file's text is given back once
//! its rows are read; what is kept of each row stays held until the claims are made.

use std::collections::HashSet;

use crate::import::csv::warnings::Warnings;
use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Rel, Stop};

const NAME: &str = "claims-csv";

/// A column a claims spreadsheet can have
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Col {
    Date,
    End,
    Provider,
    Billed,
    Paid,
    Owe,
    Ded,
    Status,
    Claim,
    Desc,
    Code,
    Kind,
    Insurer,
}

impl Col {
    pub(crate) const ALL: [Col; 13] = [
        Col::Date,
        Col::End,
        Col::Provider,
        Col::Billed,
        Col::Paid,
        Col::Owe,
        Col::Ded,
        Col::Status,
        Col::Claim,
        Col::Desc,
        Col::Code,
        Col::Kind,
        Col::Insurer,
    ];

    /// The name the column has in a mapping
    pub(crate) fn name(self) -> &'static str {
        ""
    }

    /// The column as a sentence names it
    pub(crate) fn described(self) -> &'static str {
        ""
    }

    /// The headers that name the column, as compared
    pub(crate) fn spellings(self) -> &'static [&'static str] {
        &[]
    }
}

/// The column a header names: as it stands, else without its notes in brackets and its "$", else without the words
/// that say it is an amount
pub(crate) fn field(_header: &str) -> Option<Col> {
    None
}

/// Says which of a spreadsheet's columns weren't read: those that hold something (`filled`, by place) and are none of
/// those `read`. The first few are named.
pub(crate) fn not_read(
    _warn: &mut Warnings,
    _rel: &str,
    _header: &[String],
    _filled: &[bool],
    _read: &HashSet<usize>,
) {
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "Insurance claims spreadsheet (EOB CSV)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        asks_dates: true,
        ..Flags::NONE
    },
    brings: Some(&[]),
    kinds: Some(&["claim", "rx"]),
};

/// 0.8 with every required column, above the lab spreadsheet importer's best; 0.5 without a provider column; 0.1 where
/// it is close enough to offer matching the columns by hand
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// The spreadsheets whose column names are known
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

/// The upload's claims
fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

#[cfg(test)]
#[path = "../../../tests/unit/claims_csv.rs"]
mod tests;
