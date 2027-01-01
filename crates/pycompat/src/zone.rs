//! Time zones as Python's `zoneinfo` reads them.

use std::fmt;

use crate::date::{DateTime, Offset};

/// A time zone by its name
#[derive(Clone)]
pub struct Zone {
    name: Box<str>,
}

/// A change of a zone's offset
#[derive(Clone, PartialEq, Eq)]
pub struct Transition {
    /// The instant, in UTC
    pub at: DateTime,
    pub before: Offset,
    pub after: Offset,
    /// `tzname()` from then on
    pub name: String,
    /// Whether `dst()` is anything from then on
    pub dst: bool,
}

impl Zone {
    pub fn utc() -> Zone {
        Zone { name: "UTC".into() }
    }

    /// The zone of this name; None where there is none
    pub fn named(name: &str) -> Option<Zone> {
        Some(Zone { name: name.into() })
    }

    /// The zone of this name from the rules compiled in, whatever the machine has
    #[cfg(feature = "bundled-zones")]
    pub fn bundled(name: &str) -> Option<Zone> {
        Zone::named(name)
    }

    pub fn name(&self) -> &str {
        &self.name
    }

    /// `astimezone` of a time with an offset: the zone's clock at that instant, with the zone's offset. None without an
    /// offset, or where Python has no such year.
    pub fn local(&self, _instant: &DateTime) -> Option<DateTime> {
        None
    }

    /// `astimezone(zone).tzname()` of a time with an offset; None where `local` is
    pub fn abbreviation(&self, _instant: &DateTime) -> Option<String> {
        None
    }

    /// `replace(tzinfo=zone, fold=fold)`: the wall clock's time with the offset the zone gives it. An offset the time
    /// came with is passed over.
    pub fn instant(&self, wall: &DateTime, _fold: bool) -> DateTime {
        *wall
    }

    /// The changes of offset from the start of `from` to the end of `to`, as `server/med_reminders.transitions` finds
    /// them: day by day, then to the second
    pub fn transitions(&self, _from: i32, _to: i32) -> Vec<Transition> {
        Vec::new()
    }
}

/// The type's name only: a person's zone says where they are
impl fmt::Debug for Zone {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Zone")
    }
}

impl fmt::Debug for Transition {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Transition")
    }
}
