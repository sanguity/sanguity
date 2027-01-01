//! Why a payments file is refused

use crate::Edition;
use crate::import::Rel;

use super::csv::Col;

#[derive(Clone, PartialEq, Eq)]
pub enum PaymentsRefusal {
    /// A choice that wasn't made from what was offered
    NotOffered,
    /// The upload has no spreadsheet
    NoSpreadsheet,
    /// A spreadsheet lacks columns payments need: those it lacks, and its header row's cells
    MissingColumns {
        rel: Rel,
        missing: Vec<Col>,
        cells: Vec<String>,
    },
    /// A column chosen by a place, from 0, the file doesn't have
    ColumnNotInFile { at: usize, column: Col },
    /// No payment was read from the spreadsheets: what was said of them says why
    NoneRead { said: Vec<String> },
}

impl PaymentsRefusal {
    /// The most bytes [`PaymentsRefusal::said`] takes where the sentence is long; 0 for the rest
    pub(crate) fn said_most(&self, _e: Edition) -> usize {
        0
    }

    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        match self {
            PaymentsRefusal::NotOffered => "NotOffered",
            PaymentsRefusal::NoSpreadsheet => "NoSpreadsheet",
            PaymentsRefusal::MissingColumns { .. } => "MissingColumns",
            PaymentsRefusal::ColumnNotInFile { .. } => "ColumnNotInFile",
            PaymentsRefusal::NoneRead { .. } => "NoneRead",
        }
    }
}
