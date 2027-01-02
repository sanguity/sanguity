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
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
