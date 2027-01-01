//! Why a C-CDA is refused

use crate::Edition;
use crate::import::Rel;

/// What every list of reasons starts with
const NONE_READ: &str = "None of the C-CDA documents could be read. ";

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
    pub fn said(&self, e: Edition) -> String {
        match self {
            CcdaRefusal::TooLarge { rel } => {
                format!("{rel} is larger than 25 MB, too large for a health summary.")
            }
            CcdaRefusal::Declared { rel } => format!(
                "{rel} contains a DOCTYPE or ENTITY declaration. Health summaries never need one, and it can be used \
                 to attack the server, so the file was not read."
            ),
            CcdaRefusal::TooManyTags { rel } => format!(
                "{rel} holds more than 3,000,000 tags, far more than a health summary does, so it was not read."
            ),
            CcdaRefusal::TooBigTree { rel } => {
                let more = match e {
                    Edition::Server => "more of the server's memory",
                    Edition::Phone => "more memory",
                };
                format!(
                    "{rel} would take {more} to read than a health summary does (over 320 MB), so it was not read."
                )
            }
            CcdaRefusal::NotWellFormed { rel, words } => format!(
                "{rel} is not well-formed XML ({words}). The file may be cut short or damaged; try downloading it \
                 from the portal again."
            ),
            CcdaRefusal::Encoding { rel } => format!(
                "{rel} can't be read: it says it's written in a text encoding Sanguity doesn't know."
            ),
            CcdaRefusal::MultiByte => "multi-byte encodings are not supported".to_owned(),
            CcdaRefusal::TooDeep { rel } => {
                format!("{rel} is nested deeper than a health summary is, so it was not read.")
            }
            CcdaRefusal::TooMany { rel } => format!(
                "{rel} has a tag or a line far longer than a health summary does, so it was not read."
            ),
            CcdaRefusal::NotCcda { rel } => {
                format!("{rel} is XML but not an HL7 C-CDA ClinicalDocument.")
            }
            CcdaRefusal::NoDocument => {
                "No C-CDA document was found. Upload the XML health summary from your patient \
                                        portal (often called \"Download my record\" or a CCD)."
                    .to_owned()
            }
            CcdaRefusal::NoneRead { said } => format!("{NONE_READ}{}", said.join(" ")),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            CcdaRefusal::TooLarge { .. } => "TooLarge",
            CcdaRefusal::Declared { .. } => "Declared",
            CcdaRefusal::TooManyTags { .. } => "TooManyTags",
            CcdaRefusal::TooBigTree { .. } => "TooBigTree",
            CcdaRefusal::NotWellFormed { .. } => "NotWellFormed",
            CcdaRefusal::Encoding { .. } => "Encoding",
            CcdaRefusal::MultiByte => "MultiByte",
            CcdaRefusal::TooDeep { .. } => "TooDeep",
            CcdaRefusal::TooMany { .. } => "TooMany",
            CcdaRefusal::NotCcda { .. } => "NotCcda",
            CcdaRefusal::NoDocument => "NoDocument",
            CcdaRefusal::NoneRead { .. } => "NoneRead",
        }
    }
}
