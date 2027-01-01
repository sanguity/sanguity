//! Why an export of Sanguity's own is refused, in 0.4.2's words where it has them

use crate::Edition;
use crate::import::Rel;

#[derive(Clone, PartialEq, Eq)]
pub enum OwnRefusal {
    NoData,
    /// `class` is the name Python gives what stopped the reading
    NotJson {
        rel: Rel,
        class: &'static str,
    },
    NotFinite {
        rel: Rel,
    },
    /// No object with a list of events
    NotData {
        rel: Rel,
    },
    /// A field of the journal, the insurance plans or the records requests holds another kind of value than its own
    CantLoad {
        rel: Rel,
        problems: Vec<String>,
    },
    /// Records the app can't load
    Unfit {
        problems: Vec<String>,
    },
    /// A photo that isn't kept: `what` names it
    PhotoLarge {
        what: String,
    },
    Photo {
        what: String,
        why: &'static str,
    },
}

impl OwnRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match self {
            OwnRefusal::NoData => "There's no data.json in this upload.".to_owned(),
            OwnRefusal::NotJson { rel, class } => format!("{rel} isn't readable JSON ({class})."),
            OwnRefusal::NotFinite { rel } => format!(
                "{rel} holds a number too large to keep or not a number at all (such as Infinity or NaN), so it \
                 wasn't read."
            ),
            OwnRefusal::NotData { rel } => {
                format!("{rel} isn't Sanguity data: it has no list of events.")
            }
            OwnRefusal::CantLoad { rel, problems } => {
                format!("{rel} can't be loaded: {}.", problems.join("; "))
            }
            OwnRefusal::Unfit { problems } => format!(
                "The Sanguity data or export importer returned records Sanguity can't load: {}",
                problems.join("; ")
            ),
            OwnRefusal::PhotoLarge { what } => {
                format!("{what} is larger than this server keeps.")
            }
            OwnRefusal::Photo { what, why } => format!("{what} can't be kept: {why}"),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            OwnRefusal::NoData => "OwnNoData",
            OwnRefusal::NotJson { .. } => "OwnNotJson",
            OwnRefusal::NotFinite { .. } => "OwnNotFinite",
            OwnRefusal::NotData { .. } => "OwnNotData",
            OwnRefusal::CantLoad { .. } => "OwnCantLoad",
            OwnRefusal::Unfit { .. } => "OwnUnfit",
            OwnRefusal::PhotoLarge { .. } => "OwnPhotoLarge",
            OwnRefusal::Photo { .. } => "OwnPhoto",
        }
    }
}
