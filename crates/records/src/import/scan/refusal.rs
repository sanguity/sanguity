//! Why a scanned report is refused, in 0.4.2's words

use crate::Edition;
use crate::import::Rel;
use crate::import::pdf_labs::Why;

#[derive(Clone, PartialEq, Eq)]
pub enum ScanRefusal {
    /// More than the one document, or a file that isn't one
    Alone,
    /// A picture with no words of it
    PictureFirst,
    /// The PDF can't be read
    Pdf(Rel, Why),
    /// A picture, and no text recognition to read it
    Off,
    NoWords,
    /// No layout knows it
    Unknown,
    /// Each of these labs' layouts knows it
    Several(Vec<&'static str>),
    /// This lab's report with no result read and no line to type one from
    NoResults(&'static str),
    /// A held read names no layout there is
    Layout,
    /// A line typed in has no date, and the report doesn't have exactly one
    DateNeeded,
    /// A held read that isn't one
    Held,
}

impl ScanRefusal {
    /// The sentence a person reads
    pub fn said(&self, e: Edition) -> String {
        match self {
            ScanRefusal::Alone => {
                "A document's results are read from that document alone.".to_owned()
            }
            ScanRefusal::PictureFirst => {
                "A scanned picture is read by text recognition first.".to_owned()
            }
            ScanRefusal::Pdf(rel, why) => why.said(rel, e),
            ScanRefusal::Off => {
                "This server has no text recognition, so a scanned picture can't be read."
                    .to_owned()
            }
            ScanRefusal::NoWords => {
                "No words were read from it, so it has no results to show.".to_owned()
            }
            ScanRefusal::Unknown => {
                let labs = crate::import::pdf_labs::layouts()
                    .map(|l| l.label())
                    .join(", ");
                format!(
                    "It isn't a lab report layout Sanguity knows. It can read reports from {labs}."
                )
            }
            ScanRefusal::Several(labs) => format!(
                "It looks like more than one lab's layout ({}), so it wasn't read.",
                labs.join(", ")
            ),
            ScanRefusal::NoResults(label) => {
                format!("It looks like a {label} report, but no results could be read from it.")
            }
            ScanRefusal::Layout => "The report's layout isn't one Sanguity reads.".to_owned(),
            ScanRefusal::DateNeeded => "Enter the date these results were collected.".to_owned(),
            ScanRefusal::Held => "Those values couldn't be put together as lab results.".to_owned(),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            ScanRefusal::Alone => "Alone",
            ScanRefusal::PictureFirst => "PictureFirst",
            ScanRefusal::Pdf(..) => "Pdf",
            ScanRefusal::Off => "Off",
            ScanRefusal::NoWords => "NoWords",
            ScanRefusal::Unknown => "Unknown",
            ScanRefusal::Several(_) => "Several",
            ScanRefusal::NoResults(_) => "NoResults",
            ScanRefusal::Layout => "Layout",
            ScanRefusal::DateNeeded => "DateNeeded",
            ScanRefusal::Held => "Held",
        }
    }
}
