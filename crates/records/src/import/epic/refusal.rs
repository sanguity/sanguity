//! Why a MyChart export is refused

use crate::Edition;
use crate::import::Rel;

#[derive(Clone, PartialEq, Eq)]
pub enum EpicRefusal {
    /// The upload holds no export
    NoExport,
    /// Nothing of it could be read: the first notes say why
    Nothing { said: String },
    /// A part of it holds another kind of value than an export writes there
    Shape,
    /// A day or time a hospital stay is worked out from can't be read
    Date,
    /// A zip of visit records is damaged in a way that stops the read
    Damaged { rel: Rel },
}

impl EpicRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
