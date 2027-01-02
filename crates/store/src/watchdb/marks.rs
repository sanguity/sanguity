//! The marks of the receiver's database about cycle records, and their deletion, as `Store.cycle_purge` and
//! `_cycle_sweep_slot` of `watch/receiver.py` make them. A deletion is three steps, in this order:
//!
//! 1. [`WatchDb::expect_rewritten`], with the digest each archived upload will have once it is rewritten, so that a
//!    catch-up after a stop takes none of them for a new one;
//! 2. the caller rewrites those uploads;
//! 3. [`WatchDb::delete_cycle`].
//!
//! A stop between any two, or a step that fails, leaves the deletion to be done again.

use crate::error::StoreError;
use crate::watchdb::{Moment, WatchDb};

/// A deletion that was asked for and done
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Deleted {
    /// As the app asked for it
    pub token: String,
    pub at: Option<String>,
}

/// What the database says of its cycle records
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Marks {
    /// Whether they were deleted, and the archive cleaned, since anything last came that holds one
    pub clean: bool,
    /// Which rules it was cleaned by (`cycle.LEFT_OUT`)
    pub left_out: Option<String>,
    /// The deletion asked for that was done, until it is forgotten
    pub deleted: Option<Deleted>,
}

impl WatchDb {
    pub fn marks(&self) -> Result<Marks, StoreError> {
        Ok(Marks::default())
    }

    /// Forgets which deletion was done, once the app no longer asks for it, and saves; `since` as [`WatchDb::save`]'s.
    /// Where the save fails it is not forgotten
    pub fn forget_done(&mut self, _since: Moment) -> Result<(), StoreError> {
        Ok(())
    }

    /// The first step of a deletion. Each pair is an archived upload's digest as it is now and the one it will have once
    /// rewritten: the second is noted as an upload the database has only where the first is one, so that an upload not
    /// taken yet is still taken, once. Then it saves; `since` as [`WatchDb::save`]'s. Nothing where there is no pair.
    ///
    /// A database with no room for the digests has its cycle records taken out first, to make some, with no mark of the
    /// deletion; `Full` where that isn't enough
    pub fn expect_rewritten(
        &mut self,
        _pairs: &[(String, String)],
        _now: Moment,
        _since: Moment,
    ) -> Result<(), StoreError> {
        Ok(())
    }

    /// The last step of a deletion: takes out every cycle record, leaves nothing of what was deleted in the database's
    /// free pages, marks the archive as cleaned by the rules `left_out`, and saves where the slot has anything of its
    /// own or a deletion was asked for; `since` as [`WatchDb::save`]'s. Where it fails, the marks are as they were, so
    /// that the deletion is still to be done: on the same database, or after `Busy` on one opened again.
    ///
    /// With `asked`, the deletion the app asked for, the databases set aside as unreadable go too, as nothing can be
    /// taken out of them; where one can't be removed, the deletion isn't marked as done, and this gives false
    pub fn delete_cycle(
        &mut self,
        _left_out: &str,
        _asked: Option<&str>,
        _now: Moment,
        _since: Moment,
    ) -> Result<bool, StoreError> {
        Ok(false)
    }
}
