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
        match self {
            CarespaceRefusal::NotExport => {
                "This isn't a CareSpace export: there's no api/lab_results.json with \
                                            api/lab_panels.json beside it."
                    .to_owned()
            }
            CarespaceRefusal::TooLarge { rel } => {
                format!("{rel} is larger than 25 MB, too large for a portal export.")
            }
            CarespaceRefusal::NotJson { rel } => format!(
                "{rel} isn't readable JSON. The export may be cut short; try downloading it again."
            ),
            CarespaceRefusal::NoData { rel } => {
                format!("{rel} doesn't look like a CareSpace export: it has no \"data\" list.")
            }
            CarespaceRefusal::Unexpected { rel } => format!(
                "{rel} holds a value a CareSpace export doesn't, so the export wasn't read."
            ),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            CarespaceRefusal::NotExport => "NotExport",
            CarespaceRefusal::TooLarge { .. } => "TooLarge",
            CarespaceRefusal::NotJson { .. } => "NotJson",
            CarespaceRefusal::NoData { .. } => "NoData",
            CarespaceRefusal::Unexpected { .. } => "Unexpected",
        }
    }
}
