//! Why a claims file is refused

use crate::Edition;
use crate::import::Rel;
use crate::import::said::column as listed;
use pycompat::repr::repr;
use pycompat::text::{strip, title};

use super::csv::Col;

/// The words of a sentence beside what it lists, and more
const SAID_AROUND: usize = 1024;

/// A header row's names, none of them empty
fn names(cells: &[String]) -> impl Iterator<Item = &str> {
    cells.iter().map(|c| strip(c)).filter(|c| !c.is_empty())
}

/// What a spreadsheet lacks, with headers that would do and the columns it has
fn missing_said(rel: &str, missing: &[Col], cells: &[String], e: Edition) -> String {
    let described: Vec<&str> = missing.iter().map(|c| c.described()).collect();
    let lacking = match described.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} and {last}", rest.join(", ")),
        _ => described.concat(),
    };
    let such: Vec<String> = missing
        .iter()
        .map(|c| {
            let names: Vec<String> = c
                .spellings()
                .iter()
                .take(3)
                .map(|s| repr(&title(s)))
                .collect();
            format!("{}: {}", c.described(), names.join(", "))
        })
        .collect();
    let s = if missing.len() > 1 { "s" } else { "" };
    let mut out = format!(
        "{rel} has no column for {lacking}. Name the column{s} with a header such as {}, or choose the columns by \
         hand. Columns found: ",
        such.join("; ")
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
    pub(crate) fn said_most(&self, e: Edition) -> usize {
        let each = |most: usize, n: usize| most.saturating_add(n).saturating_add(2);
        match self {
            ClaimsRefusal::MissingColumns { rel, cells, .. } => names(cells)
                .map(|name| match e {
                    Edition::Server => name.len(),
                    Edition::Phone => listed(name, e).len(),
                })
                .fold(rel.len().saturating_add(SAID_AROUND), each),
            ClaimsRefusal::NoneRead { said } => {
                said.iter().map(String::len).fold(SAID_AROUND, each)
            }
            _ => 0,
        }
    }

    /// The sentence a person reads
    pub fn said(&self, e: Edition) -> String {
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
            ClaimsRefusal::NoSpreadsheet => {
                "The upload has no spreadsheet (.csv, .tsv or .txt file) to read claims from."
                    .to_owned()
            }
            ClaimsRefusal::MissingColumns {
                rel,
                missing,
                cells,
            } => missing_said(rel, missing, cells, e),
            ClaimsRefusal::ColumnNotInFile { at, column } => format!(
                "Column {} for {} isn't in the file.",
                at.saturating_add(1),
                column.described()
            ),
            ClaimsRefusal::NoneRead { said } => {
                let mut out = "No claims could be read from the spreadsheet.".to_owned();
                if !said.is_empty() {
                    out.push(' ');
                    out.push_str(&said.join(" "));
                }
                out
            }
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
