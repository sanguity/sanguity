//! Why an Apple Health export is refused

use crate::Edition;

#[derive(Clone, PartialEq, Eq)]
pub enum AppleRefusal {
    /// The upload holds no export.xml
    NoExport,
    /// The file isn't UTF-8 text
    NotUtf8,
    /// The file declares another encoding than UTF-8
    OtherEncoding,
    /// The file declares XML entities
    Entities,
    /// The file isn't well-formed XML: what is wrong and where
    NotWellFormed { words: String },
    /// The root element isn't `<HealthData>`
    NotHealthData,
    /// Elements nested deeper than the reader goes
    TooDeep,
    /// A tag, a line or a list of attributes longer than the reader takes
    TooLong,
}

impl AppleRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
