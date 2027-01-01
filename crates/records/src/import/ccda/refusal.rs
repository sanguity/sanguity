//! Why a C-CDA is refused

use crate::Edition;
use crate::import::Rel;

#[derive(Clone, PartialEq, Eq)]
pub enum CcdaRefusal {
    TooLarge {
        rel: Rel,
    },
    Declared {
        rel: Rel,
    },
    TooManyTags {
        rel: Rel,
    },
    TooBigTree {
        rel: Rel,
    },
    NotWellFormed {
        rel: Rel,
        words: String,
    },
    Encoding {
        rel: Rel,
    },
    MultiByte,
    TooDeep {
        rel: Rel,
    },
    TooMany {
        rel: Rel,
    },
    NotCcda {
        rel: Rel,
    },
    NoDocument,
    /// Each file's own refusal
    NoneRead {
        said: Vec<String>,
    },
}

impl CcdaRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
