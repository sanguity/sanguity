//! Why a claims file is refused

use crate::Edition;
use crate::import::Rel;

/// Which insurer's export was looked for
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Insurer {
    Uhc,
    Bcbs,
}

#[derive(Clone, PartialEq, Eq)]
pub enum ClaimsRefusal {
    /// The upload has no export of the insurer's
    NoExport(Insurer),
    /// JSON that isn't an export of the insurer's
    NotExport { insurer: Insurer, rel: Rel },
    /// A file that isn't JSON or UTF-8, by the name of Python's exception
    NotJson { rel: Rel, class: &'static str },
    /// An export with no claim to read
    NoClaims { rel: Rel },
    /// A part of a claim isn't written as the insurer writes it
    Shape,
}

impl ClaimsRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        "Claims"
    }
}
