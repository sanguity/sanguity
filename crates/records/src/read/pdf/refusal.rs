//! Why a PDF is refused

use crate::Edition;

#[derive(Clone, PartialEq, Eq)]
pub enum PdfRefusal {}

impl PdfRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match *self {}
    }

    pub fn name(&self) -> &'static str {
        match *self {}
    }
}
