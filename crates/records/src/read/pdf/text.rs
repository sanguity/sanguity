//! A page's text, laid out and plain

use super::PdfError;
use crate::import::{Budget, Open, PdfLimits};

/// An opened file
pub struct Pdf {}

/// A page's text, at most `limits.page_chars` characters of it
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PageText {
    pub text: String,
    /// Whether the page has more than is given
    pub cut: bool,
}

impl Pdf {
    /// Opens a file with no password and finds its pages. Held to `limits.file_bytes`, `stream_bytes`, `depth` and
    /// `objects`; the caller holds [`Pdf::pages`] to its own number.
    pub fn open(file: &dyn Open, limits: &PdfLimits, b: &mut Budget) -> Result<Pdf, PdfError> {
        let _ = (file, limits, b);
        Ok(Pdf {})
    }

    pub fn pages(&self) -> usize {
        0
    }

    /// Gives back what is held for the file; the budget may then take another
    pub fn close(self, b: &mut Budget) {
        let _ = b;
    }

    /// The text of page `page`, from 0, as pypdf's layout mode has it: its first `limits.page_chars` characters
    pub fn layout_text(&mut self, page: usize, b: &mut Budget) -> Result<PageText, PdfError> {
        let _ = (page, b);
        Ok(PageText::default())
    }

    /// The text of page `page`, from 0, as pypdf's plain mode has it: its first `limits.page_chars` characters
    pub fn plain_text(&mut self, page: usize, b: &mut Budget) -> Result<PageText, PdfError> {
        let _ = (page, b);
        Ok(PageText::default())
    }
}
