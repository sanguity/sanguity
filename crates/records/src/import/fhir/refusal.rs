//! Why a FHIR export is refused

use crate::Edition;
use crate::import::Rel;

#[derive(Clone, PartialEq, Eq)]
pub enum FhirRefusal {
    /// No file could be read, and this one isn't JSON
    NotJson {
        rel: Rel,
        /// Where it stops being JSON: line and column
        place: Option<(u32, u32)>,
    },
    /// The upload holds no resource
    NoRecords,
    /// A part of a resource isn't shaped as FHIR's
    Shape,
}

impl FhirRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
