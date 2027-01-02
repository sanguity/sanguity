//! Who is told of what was saved

use store::error::StoreError;
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};

use crate::done::{DocId, JobId, Rev, Whose};

/// Told once a write is saved, on the thread that saved it, after the lock is let go. Nothing it does can undo the
/// write
pub trait Ears: Send + Sync {
    fn heard(&self, what: Heard);

    /// In the import's own transaction: the server's heads-up for new records. The stored key of each row is
    /// [`news_key`](crate::imports::news_key); who wants one is the server's to know
    fn imported(
        &self,
        _w: &Write<'_>,
        _p: ProfileId,
        _import: i64,
        _by: Option<UserId>,
    ) -> Result<(), StoreError> {
        Ok(())
    }

    /// The phone: builds every page once from what was just written, in the save's transaction or a copy, as a last
    /// check of a file. `since`: the newest event before it. `Err` refuses the file
    fn shows(&self, _r: &Read<'_>, _p: ProfileId, _since: Option<i64>) -> Result<(), Unshown> {
        Ok(())
    }
}

/// The pages can't be built from what was written
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Unshown;

/// What was saved
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Heard {
    JobWaits(JobId),
    DocumentsAdded(ProfileId),
    DocumentRemoved(DocId),
    RecordsChanged(ProfileId, Rev),
    SettingsChanged(Whose),
    CycleChanged(ProfileId),
    ReceiverChanged,
}
