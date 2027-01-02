//! Why a lab report is refused, in 0.4.2's words

use crate::Edition;
use crate::import::Rel;

/// Why one file of an upload isn't read
#[derive(Clone, PartialEq, Eq)]
pub enum Why {
    NotPdf,
    CantOpen,
    TooBig,
    TooSlow,
    Password,
    /// It has this many pages
    Pages(usize),
    Unreadable,
    /// No text on any page
    Scan,
    /// No layout knows it
    Unknown,
    /// Each of these labs' layouts knows it
    Several(Vec<&'static str>),
    /// This lab's report with no result read; `bare` where no line of it was left out or undated either
    NoResults {
        label: &'static str,
        bare: bool,
    },
}

impl Why {
    /// The sentence a person reads of the file `rel`
    pub fn said(&self, _rel: &str, _e: Edition) -> String {
        String::new()
    }
}

#[derive(Clone, PartialEq, Eq)]
pub enum PdfLabsRefusal {
    /// The upload holds more than PDFs
    Alongside,
    NoPdf,
    /// Why each file wasn't read
    NoneRead(Vec<(Rel, Why)>),
}

impl PdfLabsRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        match self {
            PdfLabsRefusal::Alongside => "Alongside",
            PdfLabsRefusal::NoPdf => "NoPdf",
            PdfLabsRefusal::NoneRead(_) => "NoneRead",
        }
    }
}
