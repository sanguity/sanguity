//! Why a CareSpace export is refused

use crate::Edition;

#[derive(Clone, PartialEq, Eq)]
pub enum CarespaceRefusal {}

impl CarespaceRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match *self {}
    }

    pub fn name(&self) -> &'static str {
        match *self {}
    }
}
