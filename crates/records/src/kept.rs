//! What is kept in memory of a profile's records until they change

use std::sync::Arc;
use std::time::Duration;

use crate::assemble::Assembled;
use crate::error::LogicError;
use crate::meds::doses::Dose;

pub use crate::snapshot::key::Key;

/// Whether what is made is kept: not where it is read inside a change that may be taken back
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Keep {
    Yes,
    No,
}

/// What reads the records and has its answer kept with them
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Reader {
    pub name: &'static str,
    /// Whether its answer says anything of the doses, so that a logged one takes it away. What makes the answer is given
    /// all of [`Assembled`]: one that says false reads neither the doses, nor [`Assembled::page`] or
    /// [`Assembled::whole`], which hold them, or its answer is kept past a logged dose.
    pub doses: bool,
}

/// Everything besides the records that an answer was made with
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Stamp(pub Box<[u8]>);

/// The records of the profiles last asked for
pub struct KeptRecords {}

impl KeptRecords {
    /// Keeps the records of at most `profiles` profiles
    pub fn new(_profiles: usize) -> KeptRecords {
        KeptRecords {}
    }

    /// The same, waiting at most `wait` for another that is making what is asked for
    pub fn waiting(self, _wait: Duration) -> KeptRecords {
        self
    }

    /// The records at `key`: those kept, else what `make` makes, which is kept unless `keep` says no. While one makes
    /// them, others asking for the same wait. A failed make keeps nothing, and one of an older revision doesn't take the
    /// place of a newer one's. `key` and the rows `make` reads are read from one state of the database.
    pub fn get<E: From<LogicError>>(
        &self,
        _key: &Key,
        _keep: Keep,
        _make: impl FnOnce() -> Result<Option<Assembled>, E>,
    ) -> Result<Option<Arc<Assembled>>, E> {
        Ok(None)
    }

    /// After a dose was logged, which alone moved the records from `was` to `now`: the kept records with these doses,
    /// all else shared
    pub fn doses(&self, _was: &Key, _now: Key, _doses: Vec<Dose>) {}

    /// Drops what is kept of every profile, as after a restore, when a key may come again for other records
    pub fn forget_all(&self) {}

    /// Drops what is kept of a profile
    pub fn forget(&self, _profile: i64) {}
}

impl Assembled {
    /// What a reader makes of these records for `who`, kept with them and made again when `stamp` differs
    pub fn made<T: Send + Sync + 'static>(
        &self,
        _what: Reader,
        _who: Option<i64>,
        _stamp: Stamp,
        _make: impl FnOnce(&Assembled) -> Result<T, LogicError>,
    ) -> Result<Arc<T>, LogicError> {
        Err(LogicError::Taken)
    }
}
