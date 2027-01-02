//! A page for text recognition: its text, or its picture, or why it has neither
//!
//! As 0.4.2's page reader has it, over pypdf 7.4.1: a page with 32 letters and digits of its own is read from its text;
//! any other gives the largest picture its resources name, as a file that Tesseract reads.

use super::PdfError;
use super::text::Pdf;
use crate::import::Budget;

/// How a page's own text is taken out
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reading {
    /// In the order it is drawn
    Plain,
    /// With its columns kept; a page with more text than `limits.page_chars` gives [`NoPicture::Words`]
    Layout,
}

/// What kind of file a picture is
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PictureKind {
    Jpg,
    Tif,
    Pbm,
    Pgm,
    Ppm,
}

impl PictureKind {
    /// The word 0.4.2 has for it
    pub fn said(self) -> &'static str {
        ""
    }
}

/// Why a page gives neither text nor a picture
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NoPicture {
    /// Its resources name none
    Absent,
    /// More than [`MAX_PIXELS`], as the file says its size
    TooBig,
    NotAKindRead,
    /// Fewer bytes than its size needs
    Short,
    /// More text of its own than is kept, which would lose its last rows
    Words,
    /// Something of the page or of its picture can't be read
    Unreadable,
}

impl NoPicture {
    /// The words 0.4.2 has for it
    pub fn said(self) -> &'static str {
        ""
    }
}

/// What one page gives text recognition
#[derive(Clone, PartialEq, Eq)]
pub enum PageFor {
    /// Its own text, at most `limits.page_chars` characters: nothing is to be recognised
    Text(String),
    /// A picture file, and its pixels to the inch across the page, 70 to 1200. A JPEG or a fax's TIFF is as the PDF
    /// holds it, so its own header says its size and kind, which may be neither what `kind` nor the PDF says. At most
    /// three bytes a pixel of [`MAX_PIXELS`] and a header
    Picture {
        kind: PictureKind,
        bytes: Vec<u8>,
        dpi: u32,
    },
    Nothing(NoPicture),
}

impl std::fmt::Debug for PageFor {
    /// Neither the text nor the picture
    fn fmt(&self, _f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        Ok(())
    }
}

/// Page `page`, from 0, for text recognition. Whatever is wrong with the page or its picture is answered; an error is
/// a page that isn't there, or the budget spent.
pub fn page_for_words(
    _pdf: &mut Pdf,
    _page: usize,
    _reading: Reading,
    _b: &mut Budget,
) -> Result<PageFor, PdfError> {
    Ok(PageFor::Nothing(NoPicture::Absent))
}
