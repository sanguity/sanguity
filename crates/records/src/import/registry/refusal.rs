//! Why an upload, before or after its importer reads it, is refused

use pycompat::repr::repr;

use crate::Edition;

#[derive(Clone, PartialEq, Eq)]
pub enum RegistryRefusal {
    NoImporter {
        name: String,
    },
    /// Nothing of the upload can have its columns matched
    CantMatch,
    /// Records of a part or kind their importer never brings
    Beyond,
}

impl RegistryRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match self {
            RegistryRefusal::NoImporter { name } => {
                format!("There's no importer called {}.", repr(name))
            }
            RegistryRefusal::CantMatch => {
                "These files can't be matched as a lab spreadsheet.".to_owned()
            }
            RegistryRefusal::Beyond => {
                "What came back from reading these files isn't something Sanguity can \
                                        use, so nothing was read."
                    .to_owned()
            }
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            RegistryRefusal::NoImporter { .. } => "NoImporter",
            RegistryRefusal::CantMatch => "CantMatch",
            RegistryRefusal::Beyond => "Beyond",
        }
    }
}
