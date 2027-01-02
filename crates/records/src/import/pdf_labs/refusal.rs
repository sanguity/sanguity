//! Why a lab report is refused, in 0.4.2's words

use super::importer::layouts;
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
    pub fn said(&self, rel: &str, e: Edition) -> String {
        match self {
            Why::NotPdf => format!("{rel} isn't a PDF, whatever its name says."),
            Why::CantOpen => format!("{rel} couldn't be opened."),
            Why::TooBig => {
                format!("{rel} is larger than 20 MB, which is too big for a lab report.")
            }
            Why::TooSlow => {
                format!("{rel} took more than 30 seconds to read, so it was left out.")
            }
            Why::Password => format!(
                "{rel} is password-protected. Save a copy without the password and upload that."
            ),
            Why::Pages(n) => {
                format!("{rel} has {n} pages; lab reports of more than 40 pages aren't read.")
            }
            Why::Unreadable => {
                format!("{rel} isn't a PDF that can be read (it may be damaged).")
            }
            Why::Scan if e == Edition::Phone => format!(
                "{rel} has no text in it: it looks like a scan or a photo of a report, and Sanguity reads results only \
                 from a PDF with text."
            ),
            Why::Scan => format!(
                "{rel} has no text in it: it looks like a scan or a photo of a report. Upload files can't read scanned \
                 reports yet: add it as a document and choose “Read lab results from this…” in it, download the report \
                 from the lab's patient portal as a PDF, or type the results in."
            ),
            Why::Unknown => {
                let labs = layouts().map(|l| l.label()).join(", ");
                format!(
                    "{rel} isn't a lab report layout Sanguity knows. It can read reports from {labs}. If yours is from \
                     one of those labs, its layout may have changed: please open an issue with an anonymised sample."
                )
            }
            Why::Several(labs) => format!(
                "{rel} looks like more than one lab's layout ({}), so it wasn't read.",
                labs.join(", ")
            ),
            Why::NoResults { label, bare } => {
                let why = if *bare {
                    " It has no collection date or results table."
                } else {
                    ""
                };
                format!(
                    "{rel} looks like a {label} report, but no results could be read from it.{why}"
                )
            }
        }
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
    pub fn said(&self, e: Edition) -> String {
        match self {
            PdfLabsRefusal::Alongside => {
                "Lab report PDFs are read on their own: upload the PDFs without the other files."
                    .to_owned()
            }
            PdfLabsRefusal::NoPdf => "The upload has no PDF in it.".to_owned(),
            PdfLabsRefusal::NoneRead(files) => {
                let said: Vec<String> = files.iter().map(|(rel, why)| why.said(rel, e)).collect();
                said.join(" ")
            }
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            PdfLabsRefusal::Alongside => "Alongside",
            PdfLabsRefusal::NoPdf => "NoPdf",
            PdfLabsRefusal::NoneRead(_) => "NoneRead",
        }
    }
}
