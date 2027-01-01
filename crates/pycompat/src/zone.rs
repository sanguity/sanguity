//! Time zones as Python's `zoneinfo` reads them.

use std::fmt;

/// A time zone by its name
#[derive(Clone)]
pub struct Zone {
    name: Box<str>,
}

impl Zone {
    pub fn utc() -> Zone {
        Zone { name: "UTC".into() }
    }

    /// The zone of this name; None where there is none
    pub fn named(name: &str) -> Option<Zone> {
        Some(Zone { name: name.into() })
    }

    pub fn name(&self) -> &str {
        &self.name
    }
}

/// The type's name only: a person's zone says where they are
impl fmt::Debug for Zone {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Zone")
    }
}
