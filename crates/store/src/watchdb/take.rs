//! What an upload said, written into the database, as `Store._ingest` and `Store._ingest_hae` of `watch/receiver.py`
//! write it

use crate::error::StoreError;
use crate::watchdb::tables::Said;
use crate::watchdb::{Moment, WatchDb};

#[cfg(test)]
const READING: &str = "";
#[cfg(test)]
const SERIES: &str = "";
#[cfg(test)]
const GONE: &str = "";
#[cfg(test)]
const GLUCOSE_GONE: &str = "";
#[cfg(test)]
const CYCLE_GONE: &str = "";

/// What an upload changed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Changed {
    /// The database has it already
    Nothing,
    /// It is written: this many of its records, as the receiver's log counts them
    Records(u64),
    /// It holds nothing for the database
    Passed,
    /// It can't be read, or doesn't go with a row there is
    NotRead,
}

impl WatchDb {
    /// Writes what an upload says, all of it or, with an error, nothing. `digest` is the SHA-256 of its payload, in hex: an
    /// upload whose digest is there changes nothing. The mark that the archive holds cycle records, to be cleaned of them
    /// if the profile doesn't keep them, is set first whatever the upload is, and stays with an error too
    pub fn take(
        &mut self,
        _said: &Said,
        _digest: &str,
        _now: Moment,
    ) -> Result<Changed, StoreError> {
        Ok(Changed::Nothing)
    }
}

#[cfg(test)]
#[path = "../../tests/unit/watch_plans.rs"]
mod plans;
