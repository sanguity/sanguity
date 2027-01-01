//! Time zones as Python's `zoneinfo` reads them.

use std::fmt;

use jiff::Timestamp;
use jiff::civil;
use jiff::tz::{AmbiguousOffset, TimeZone, TimeZoneDatabase};

use crate::date::{Date, DateTime, Offset};

const DAY: i64 = 86_400;
/// 1970-01-01's `toordinal()`
const EPOCH: i64 = 719_163;
/// The longest name a time zone setting takes
const NAME: usize = 64;

/// A time zone by its name
#[derive(Clone)]
pub struct Zone {
    name: Box<str>,
    rules: TimeZone,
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
        Zone {
            name: "UTC".into(),
            rules: TimeZone::UTC,
        }
    }

    /// The zone of this name, spelled as the machine's time zone database spells it; None where there is none. A phone,
    /// which has no such database, reads the rules compiled in.
    pub fn named(name: &str) -> Option<Zone> {
        Zone::from(jiff::tz::db(), name)
    }

    /// The zone of this name from the rules compiled in, whatever the machine has
    #[cfg(feature = "bundled-zones")]
    pub fn bundled(name: &str) -> Option<Zone> {
        Zone::from(&TimeZoneDatabase::bundled(), name)
    }

    fn from(database: &TimeZoneDatabase, name: &str) -> Option<Zone> {
        if name == "UTC" {
            return Some(Zone::utc());
        }
        if !shaped(name) {
            return None;
        }
        let rules = database.get(name).ok()?;
        // the database takes any letter case, which Python doesn't; its zone for what nobody knows has no name
        (rules.iana_name() == Some(name)).then(|| Zone {
            name: name.into(),
            rules,
        })
    }

    pub fn name(&self) -> &str {
        &self.name
    }

    /// `astimezone` of a time with an offset: the zone's clock at that instant, with the zone's offset. None without an
    /// offset, or where Python has no such year.
    pub fn local(&self, instant: &DateTime) -> Option<DateTime> {
        let utc = instant.to_utc()?;
        let seconds = epoch_seconds(&utc);
        let offset = self.offset(seconds);
        at(seconds + i64::from(offset), utc.micro, offset)
    }

    /// `astimezone(zone).tzname()` of a time with an offset; None where `local` is
    pub fn abbreviation(&self, instant: &DateTime) -> Option<String> {
        // Python names no time it can't read on this zone's clock
        self.local(instant)?;
        let there = timestamp(epoch_seconds(&instant.to_utc()?));
        Some(self.rules.to_offset_info(there).abbreviation().to_owned())
    }

    /// `replace(tzinfo=zone, fold=fold)`: the wall clock's time with the offset the zone gives it. An offset the time
    /// came with is passed over.
    pub fn instant(&self, wall: &DateTime, fold: bool) -> DateTime {
        DateTime {
            offset: Some(Offset(self.wall_offset(wall, fold), 0)),
            ..*wall
        }
    }

    /// The changes of offset from the start of `from` to the end of `to`, as `server/med_reminders.transitions` finds
    /// them: day by day, then to the second. Empty where Python has no time to start or end at.
    pub fn transitions(&self, from: i32, to: i32) -> Vec<Transition> {
        let mut changes = Vec::new();
        let (Some(mut day), Some(end)) = (new_year(from), to.checked_add(1).and_then(new_year))
        else {
            return changes;
        };
        let mut previous = self.offset(day);
        while day < end {
            let next = day + DAY;
            let offset = self.offset(next);
            if offset != previous {
                let (mut low, mut high) = (day, next);
                while high - low > 1 {
                    let middle = (low + high).div_euclid(2);
                    if self.offset(middle) == previous {
                        low = middle;
                    } else {
                        high = middle;
                    }
                }
                let there = self.rules.to_offset_info(timestamp(high));
                if let Some(instant) = at(high, 0, 0) {
                    changes.push(Transition {
                        at: instant,
                        before: Offset(previous, 0),
                        after: Offset(offset, 0),
                        name: there.abbreviation().to_owned(),
                        dst: there.dst().is_dst(),
                    });
                }
                previous = offset;
            }
            day = next;
        }
        changes
    }

    /// Seconds east of UTC at an instant, given as seconds from 1970
    fn offset(&self, seconds: i64) -> i32 {
        self.rules
            .to_offset_info(timestamp(seconds))
            .offset()
            .seconds()
    }

    /// Seconds east of UTC of a wall clock time. Of one that comes twice, `fold` takes the later; of one the clock
    /// skips, it takes the offset after the change, and without it the one before.
    fn wall_offset(&self, wall: &DateTime, fold: bool) -> i32 {
        let civil = (|| {
            civil::DateTime::new(
                i16::try_from(wall.date.year).ok()?,
                i8::try_from(wall.date.month).ok()?,
                i8::try_from(wall.date.day).ok()?,
                i8::try_from(wall.hour).ok()?,
                i8::try_from(wall.minute).ok()?,
                i8::try_from(wall.second).ok()?,
                0,
            )
            .ok()
        })();
        // only a time that isn't one is none of these
        let Some(civil) = civil else { return 0 };
        match self.rules.to_ambiguous_timestamp(civil).offset() {
            AmbiguousOffset::Unambiguous { offset } => offset,
            AmbiguousOffset::Gap { before, after } | AmbiguousOffset::Fold { before, after } => {
                if fold {
                    after
                } else {
                    before
                }
            }
        }
        .seconds()
    }
}

/// Whether a name is one a time zone setting takes (server/server_settings.py's time_zone): up to three parts of ASCII
/// letters, digits, `_`, `+` and `-`, so none that says where a file is
fn shaped(name: &str) -> bool {
    let part = |part: &str| {
        !part.is_empty()
            && part
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'+' | b'-'))
    };
    name.len() <= NAME
        && name.starts_with(|c: char| c.is_ascii_alphabetic())
        && name.split('/').count() <= 3
        && name.split('/').all(part)
}

/// The last day or so of 9999 is past what jiff calls an instant; no zone changes its clocks there
fn timestamp(seconds: i64) -> Timestamp {
    let within = seconds.clamp(Timestamp::MIN.as_second(), Timestamp::MAX.as_second());
    Timestamp::from_second(within).unwrap_or(Timestamp::UNIX_EPOCH)
}

fn epoch_seconds(time: &DateTime) -> i64 {
    (time.date.ordinal() - EPOCH) * DAY
        + i64::from(time.hour) * 3600
        + i64::from(time.minute) * 60
        + i64::from(time.second)
}

/// The time `seconds` from 1970-01-01T00:00, with this offset; None outside years 1 to 9999
fn at(seconds: i64, micro: u32, offset: i32) -> Option<DateTime> {
    let within = seconds.rem_euclid(DAY);
    Some(DateTime {
        date: Date::from_ordinal(EPOCH + seconds.div_euclid(DAY))?,
        hour: u8::try_from(within / 3600).ok()?,
        minute: u8::try_from(within / 60 % 60).ok()?,
        second: u8::try_from(within % 60).ok()?,
        micro,
        offset: Some(Offset(offset, 0)),
    })
}

/// 1 January of a year, 00:00 UTC, as seconds from 1970; None for a year Python has no time in
fn new_year(year: i32) -> Option<i64> {
    let date = Date {
        year: u16::try_from(year)
            .ok()
            .filter(|y| (1..=9999).contains(y))?,
        month: 1,
        day: 1,
    };
    Some((date.ordinal() - EPOCH) * DAY)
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

#[cfg(test)]
#[path = "../tests/unit/zone_names.rs"]
mod names;
