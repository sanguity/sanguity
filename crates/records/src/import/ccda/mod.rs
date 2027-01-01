//! C-CDA health summaries: documents loaded, and their records collected

pub mod doc;
pub mod family;
mod importer;
pub mod medicines;
mod out;
pub(in crate::import) use out::{heap, hold_noted};
pub mod problems;
mod refusal;
pub mod results;
pub mod vaccines;
pub mod visits;
pub mod vitals;

pub(in crate::import) use doc::MAX_BYTES;
pub use doc::{Doc, Page, Section, header_org, load, sections_said, unread_sections};
pub use importer::IMPORTER;
pub(in crate::import) use importer::{head, whole};
pub use out::{Coded, Out, Record, Series, Withdrawal};
pub use refusal::CcdaRefusal;

/// An HL7 time (`YYYYMMDDHHMMSS±ZZZZ`, any precision past the year) as it is stored, None where it isn't one or isn't
/// on the calendar
pub fn time(value: &str) -> Option<String> {
    doc::time_noted(value, &mut Vec::new())
}
