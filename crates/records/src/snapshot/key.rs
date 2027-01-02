//! What says which kept records these are

use pycompat::date::Date;

/// A profile at one revision of its records on one day in one zone; `created` tells a new profile with an old one's id
/// from it
#[derive(Clone, PartialEq, Eq)]
pub struct Key {
    pub profile: i64,
    pub rev: i64,
    pub created: i64,
    pub today: Date,
    /// The zone's name
    pub zone: Box<str>,
}
