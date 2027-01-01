//! Why a payments file is refused

use crate::Edition;
use crate::import::Rel;
use crate::import::said::column as listed;
use pycompat::text::strip;

use super::csv::Col;
use super::ofx_read::OfxRefusal;
use super::qif::QifRefusal;

/// The words of a sentence beside what it lists, and more
const SAID_AROUND: usize = 1024;

/// A header row's names, none of them empty
fn names(cells: &[String]) -> impl Iterator<Item = &str> {
    cells.iter().map(|c| strip(c)).filter(|c| !c.is_empty())
}

/// What a spreadsheet lacks, and the columns it has
fn missing_said(rel: &str, missing: &[Col], cells: &[String], e: Edition) -> String {
    let described: Vec<&str> = missing.iter().map(|c| c.described()).collect();
    let lacking = match described.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} and {last}", rest.join(", ")),
        _ => described.concat(),
    };
    let mut out = format!(
        "{rel} has no column for {lacking}. Name the columns Date, Paid to and Amount (Paid with and Memo if it has \
         them), or choose the columns by hand. Columns found: "
    );
    let mut between = "";
    for name in names(cells) {
        out.push_str(between);
        out.push_str(&listed(name, e));
        between = ", ";
    }
    if between.is_empty() {
        out.push_str("nothing");
    }
    out.push('.');
    out
}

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
    /// A QIF upload's own
    Qif(QifRefusal),
    /// The upload has no Firefly III transactions export
    NoFirefly,
    /// The upload has more transactions than are read, and passes that number in this file
    FireflyTooMany { rel: Rel },
    /// A row of a Firefly III export that can't be read, by the line it fails on, from 1
    FireflyBroken {
        rel: Rel,
        line: usize,
        words: String,
    },
    /// The OFX and QFX importer's own
    Ofx(OfxRefusal),
}

impl PaymentsRefusal {
    /// The most bytes [`PaymentsRefusal::said`] takes where the sentence is long; 0 for the rest
    pub(crate) fn said_most(&self, e: Edition) -> usize {
        let each = |most: usize, n: usize| most.saturating_add(n).saturating_add(2);
        match self {
            PaymentsRefusal::MissingColumns { rel, cells, .. } => names(cells)
                .map(|name| match e {
                    Edition::Server => name.len(),
                    Edition::Phone => listed(name, e).len(),
                })
                .fold(rel.len().saturating_add(SAID_AROUND), each),
            PaymentsRefusal::NoneRead { said } => {
                said.iter().map(String::len).fold(SAID_AROUND, each)
            }
            _ => 0,
        }
    }

    /// The sentence a person reads
    pub fn said(&self, e: Edition) -> String {
        match self {
            PaymentsRefusal::NotOffered => {
                "Choose only from what this file's review offered.".to_owned()
            }
            PaymentsRefusal::NoSpreadsheet => {
                "The upload has no spreadsheet (.csv, .tsv or .txt file) to read payments from."
                    .to_owned()
            }
            PaymentsRefusal::MissingColumns {
                rel,
                missing,
                cells,
            } => missing_said(rel, missing, cells, e),
            PaymentsRefusal::ColumnNotInFile { at, column } => format!(
                "Column {} for {} isn't in the file.",
                at.saturating_add(1),
                column.described()
            ),
            PaymentsRefusal::NoneRead { said } => {
                let mut out = "No payments could be read from the spreadsheet.".to_owned();
                if !said.is_empty() {
                    out.push(' ');
                    out.push_str(&said.join(" "));
                }
                out
            }
            PaymentsRefusal::Qif(own) => own.said(),
            PaymentsRefusal::NoFirefly => {
                "The upload has no Firefly III transactions export (.csv) to read.".to_owned()
            }
            PaymentsRefusal::FireflyTooMany { rel } => format!(
                "{rel} has more than 50,000 transactions. Export a shorter span of dates from Firefly III and upload \
                 that."
            ),
            PaymentsRefusal::FireflyBroken { rel, line, words } => {
                format!("{rel} couldn't be read as a Firefly III export near line {line}: {words}.")
            }
            PaymentsRefusal::Ofx(own) => own.said(),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            PaymentsRefusal::NotOffered => "NotOffered",
            PaymentsRefusal::NoSpreadsheet => "NoSpreadsheet",
            PaymentsRefusal::MissingColumns { .. } => "MissingColumns",
            PaymentsRefusal::ColumnNotInFile { .. } => "ColumnNotInFile",
            PaymentsRefusal::NoneRead { .. } => "NoneRead",
            PaymentsRefusal::Qif(own) => own.name(),
            PaymentsRefusal::NoFirefly => "NoFirefly",
            PaymentsRefusal::FireflyTooMany { .. } => "FireflyTooMany",
            PaymentsRefusal::FireflyBroken { .. } => "FireflyBroken",
            PaymentsRefusal::Ofx(own) => own.name(),
        }
    }
}
