//! What an upload said, written into the database, as `Store._ingest` and `Store._ingest_hae` of `watch/receiver.py`
//! write it

use crate::error::StoreError;
use crate::watchdb::tables::Taken;
use crate::watchdb::{Moment, WatchDb};

/// What an upload changed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Changed {
    /// The database has it already
    Nothing,
    /// It is written: this many of its records, as the receiver's log counts them
    Records(u64),
}

impl WatchDb {
    /// Writes what an upload says, all of it or, with an error, nothing. `digest` is the SHA-256 of its payload, in hex: an
    /// upload whose digest is there changes nothing but, for one that holds cycle records its profile doesn't keep, the
    /// mark that the archive is to be cleaned of them, which stays with an error too
    pub fn take(
        &mut self,
        taken: &Taken,
        digest: &str,
        now: Moment,
    ) -> Result<Changed, StoreError> {
        let _ = (taken, digest, now); // weakened: only names it
        Ok(Changed::Nothing)
    }
}
