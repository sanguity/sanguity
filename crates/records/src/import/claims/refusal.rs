//! Why a claims file is refused

use crate::Edition;
use crate::import::Rel;

use super::csv::Col;

/// Which insurer's export was looked for
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Insurer {
    Uhc,
    Bcbs,
}

#[derive(Clone, PartialEq, Eq)]
pub enum ClaimsRefusal {
    /// The upload has no export of the insurer's
    NoExport(Insurer),
    /// JSON that isn't an export of the insurer's
    NotExport { insurer: Insurer, rel: Rel },
    /// A file that isn't JSON or UTF-8, by the name of Python's exception
    NotJson { rel: Rel, class: &'static str },
    /// An export with no claim to read
    NoClaims { rel: Rel },
    /// A part of a claim isn't written as the insurer writes it
    Shape,
    /// The upload has no spreadsheet
    NoSpreadsheet,
    /// A spreadsheet lacks columns claims need: those it lacks, and its header row's cells
    MissingColumns {
        rel: Rel,
        missing: Vec<Col>,
        cells: Vec<String>,
    },
    /// A column chosen by a place, from 0, the file doesn't have
    ColumnNotInFile { at: usize, column: Col },
    /// No claim was read from the spreadsheets: what was said of them says why
    NoneRead { said: Vec<String> },
}

impl ClaimsRefusal {
    /// The most bytes [`ClaimsRefusal::said`] takes where the sentence is long; 0 for the rest
    pub(crate) fn said_most(&self, _e: Edition) -> usize {
        0
    }

    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match self {
            ClaimsRefusal::NoExport(Insurer::Uhc) => {
                "This upload has no UnitedHealthcare claims.json: no JSON file \
                 with a list of claims was found."
                    .to_owned()
            }
            ClaimsRefusal::NoExport(Insurer::Bcbs) => {
                "This upload has no Blue Cross Blue Shield claims.json: no \
                 JSON file of claim details was found."
                    .to_owned()
            }
            ClaimsRefusal::NotExport {
                insurer: Insurer::Uhc,
                rel,
            } => format!(
                "{rel} isn't a UnitedHealthcare claims export: it has no \"list\" of claims."
            ),
            ClaimsRefusal::NotExport {
                insurer: Insurer::Bcbs,
                rel,
            } => format!(
                "{rel} isn't a Blue Cross Blue Shield claims export: it has no \"details\" of claims."
            ),
            ClaimsRefusal::NotJson { rel, class } => {
                format!("{rel} isn't readable JSON ({class}).")
            }
            ClaimsRefusal::NoClaims { rel } => format!("{rel} has no claims in it."),
            ClaimsRefusal::NoSpreadsheet
            | ClaimsRefusal::MissingColumns { .. }
            | ClaimsRefusal::ColumnNotInFile { .. }
            | ClaimsRefusal::NoneRead { .. } => String::new(),
            ClaimsRefusal::Shape => {
                "A part of a claim in this upload isn't written as insurers write it, so the \
                 upload wasn't read."
                    .to_owned()
            }
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            ClaimsRefusal::NoExport(_) => "NoExport",
            ClaimsRefusal::NotExport { .. } => "NotExport",
            ClaimsRefusal::NotJson { .. } => "NotJson",
            ClaimsRefusal::NoClaims { .. } => "NoClaims",
            ClaimsRefusal::Shape => "Shape",
            ClaimsRefusal::NoSpreadsheet => "NoSpreadsheet",
            ClaimsRefusal::MissingColumns { .. } => "MissingColumns",
            ClaimsRefusal::ColumnNotInFile { .. } => "ColumnNotInFile",
            ClaimsRefusal::NoneRead { .. } => "NoneRead",
        }
    }
}
