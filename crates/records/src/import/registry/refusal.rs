//! Why an upload, before or after its importer reads it, is refused

use crate::Edition;

#[derive(Clone, PartialEq, Eq)]
pub enum RegistryRefusal {}

impl RegistryRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match *self {}
    }

    pub fn name(&self) -> &'static str {
        match *self {}
    }
}
