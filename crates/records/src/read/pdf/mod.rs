//! PDF files: their pages and the text on them, as pypdf 7.4.1 reads them
//!
//! A port of pypdf 7.4.1 (BSD-3-Clause): its notice is docker/licenses/pypdf-LICENSE.txt

mod cmap;
mod content;
mod crypt;
pub mod document;
mod filters;
mod font;
pub mod image;
mod layout;
mod parse;
mod plain;
mod refusal;
mod tables;
pub mod text;

pub use refusal::PdfRefusal;
pub use text::{PageText, Pdf};

#[cfg(test)]
#[path = "../../../tests/unit/pdf_crypt.rs"]
mod crypt_tests;
#[cfg(test)]
#[path = "../../../tests/unit/pdf_sum.rs"]
mod sum_tests;
#[cfg(test)]
#[path = "../../../tests/unit/pdf_tables.rs"]
mod tables_tests;

use crate::import::Stop;

/// Why a file or a page of it isn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PdfError {
    /// A password is asked for
    Password,
    /// It doesn't start as a PDF does and can't be read as one
    NotPdf,
    Damaged,
    /// Past a limit of size, count or work
    TooMuch,
}

impl From<Stop> for PdfError {
    fn from(_: Stop) -> PdfError {
        PdfError::TooMuch
    }
}
