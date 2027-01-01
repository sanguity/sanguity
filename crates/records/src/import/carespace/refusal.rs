//! Why a CareSpace export is refused

use crate::Edition;
use crate::import::Rel;

#[derive(Clone, PartialEq, Eq)]
pub enum CarespaceRefusal {
    /// The two JSON files aren't there beside each other
    NotExport,
    TooLarge {
        rel: Rel,
    },
    NotJson {
        rel: Rel,
    },
    /// No list under "data"
    NoData {
        rel: Rel,
    },
    /// A value of a kind an export never has, where 0.4.2 stops with an error of its own
    Unexpected {
        rel: Rel,
    },
}

impl CarespaceRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
