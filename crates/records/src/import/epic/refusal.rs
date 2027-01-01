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
        match self {
            EpicRefusal::NoExport => {
                "This doesn't look like an Epic MyChart export: there's no test-results/, messages/ or letters/ folder \
                 with the JSON files the export tool writes."
                    .to_owned()
            }
            EpicRefusal::Nothing { said } => {
                format!("Nothing in the Epic MyChart export could be read. {said}")
            }
            EpicRefusal::Shape => "Part of the Epic MyChart export isn't shaped as an export's is, so it wasn't read."
                .to_owned(),
            EpicRefusal::Date => "A date of a hospital stay in the Epic MyChart export can't be read, so the export \
                                  wasn't read."
                .to_owned(),
            EpicRefusal::Damaged { rel } => {
                format!("{rel} is damaged, so the Epic MyChart export wasn't read.")
            }
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            EpicRefusal::NoExport => "EpicNoExport",
            EpicRefusal::Nothing { .. } => "EpicNothing",
            EpicRefusal::Shape => "EpicShape",
            EpicRefusal::Date => "EpicDate",
            EpicRefusal::Damaged { .. } => "EpicDamaged",
        }
    }
}
