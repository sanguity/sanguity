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
    /// Of an export written again: more than is kept back at once stands between two places where it can be written
    TooLongToRewrite,
    /// Of an export written again: its DOCTYPE changes what a record's attributes say
    AttributesDeclared,
}

impl AppleRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match self {
            AppleRefusal::NoExport => "No export.xml found. In the Health app, tap your picture, then Export All Health \
                                       Data, and upload the zip it makes (or the export.xml inside it)."
                .to_owned(),
            AppleRefusal::NotUtf8 => "This export.xml isn't UTF-8 text, so it isn't an Apple Health export as the \
                                      iPhone writes it."
                .to_owned(),
            AppleRefusal::OtherEncoding => "This export.xml declares a text encoding other than UTF-8, which Apple \
                                            Health never writes."
                .to_owned(),
            AppleRefusal::Entities => "This export.xml declares XML entities, which Apple Health exports never do; it \
                                       was refused rather than expanded."
                .to_owned(),
            AppleRefusal::NotWellFormed { words } => format!(
                "export.xml isn't well-formed XML ({words}). The export may be cut short; try exporting again from \
                 the Health app."
            ),
            AppleRefusal::NotHealthData => {
                "This file isn't an Apple Health export: its root element isn't <HealthData>.".to_owned()
            }
            AppleRefusal::TooDeep => {
                "This export.xml is nested more than 1000 levels deep, so it wasn't read.".to_owned()
            }
            AppleRefusal::TooLong => "This export.xml holds a tag or a line far longer than Apple Health writes, so \
                                      it wasn't read."
                .to_owned(),
            AppleRefusal::TooLongToRewrite => "export.xml holds a tag or a record far longer than Apple Health \
                                               writes; it was left as it came."
                .to_owned(),
            AppleRefusal::AttributesDeclared => "This export.xml declares values or types for its records' \
                                                 attributes, which Apple Health exports never do; it was left as \
                                                 it came."
                .to_owned(),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            AppleRefusal::NoExport => "NoExport",
            AppleRefusal::NotUtf8 => "NotUtf8",
            AppleRefusal::OtherEncoding => "OtherEncoding",
            AppleRefusal::Entities => "Entities",
            AppleRefusal::NotWellFormed { .. } => "NotWellFormed",
            AppleRefusal::NotHealthData => "NotHealthData",
            AppleRefusal::TooDeep => "TooDeep",
            AppleRefusal::TooLong => "TooLong",
            AppleRefusal::TooLongToRewrite => "TooLongToRewrite",
            AppleRefusal::AttributesDeclared => "AttributesDeclared",
        }
    }
}
