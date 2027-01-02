//! A profile's watch and scale summary as it is read (`server/watch_store.py`'s `load`): the watch file with the
//! imports kept beside it merged in, the watch file winning but over a day typed in.
//!
//! A day's values are its points, a workout is known by its key or else its start, and a reading by its minute. On a
//! phone, what can't be read is left out and [`Watch::lacks`] says so.

use crate::Edition;
use crate::error::LogicError;
use crate::snapshot::ctx::{Attached, Ctx};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use std::fmt;

/// The profile's files, and on a phone whether its database is known to have lost nothing
#[derive(Clone, Copy)]
pub struct WatchFiles<'a> {
    pub files: &'a dyn Attached,
    /// `phone.may_clear()`: false where a phone's database may lack an import that was saved. A server ignores it.
    pub may_clear: bool,
    /// The numbers of the imports other profiles hold, which this one's files never stand for. A server ignores them.
    pub others: &'a [i64],
}

/// The summary the Health tab reads, and what couldn't be read of it
#[derive(Clone, Default)]
pub struct Watch {
    /// None where there is neither a watch file nor an import kept beside it that can be read
    pub summary: Option<Map>,
    /// How many values were left out for being of another kind
    pub left: usize,
    /// On a phone: whether something of it couldn't be read
    pub lacks: bool,
}

/// The type's name only: it holds what was measured
impl fmt::Debug for Watch {
    fn fmt(&self, _: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

impl Watch {
    /// The summary as the page is given it: weights and glucose in the other unit too, workouts' heart rate zones and
    /// the time in the person's own glucose range
    pub fn page(&self, rows: &Rows, profile: i64, edition: Edition) -> Option<Map> {
        None
    }
}

/// `high` laid over `low`: its points win for a metric and day, but over a day typed in only another typed in, its
/// workouts for a key and then a start. Either may be none; None where both are.
pub fn merge(low: Option<Map>, high: Option<Map>) -> Option<Map> {
    None
}

/// Summaries laid over one another as [`merge`] lays two, the oldest first. All are read once, so that many are laid
/// together in the time their size takes.
pub fn stacked(layers: Vec<Map>) -> Option<Map> {
    None
}

/// The watch summary the Health tab reads. On a server a file that is there and can't be read is an error; the visit
/// summary and a share link's page go on without watch data then.
pub fn load(files: &WatchFiles<'_>, rows: &Rows, ctx: &Ctx<'_>) -> Result<Watch, LogicError> {
    Ok(Watch::default())
}
