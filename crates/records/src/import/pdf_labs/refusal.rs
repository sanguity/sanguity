//! Why a lab report is refused

use crate::Edition;

#[derive(Clone, PartialEq, Eq)]
pub enum PdfLabsRefusal {}

impl PdfLabsRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match *self {}
    }

    pub fn name(&self) -> &'static str {
        match *self {}
    }
}
