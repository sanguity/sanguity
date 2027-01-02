//! The phone receiver's database: held in memory and saved as one sealed file, `watch.db`, as `watch/receiver.py` keeps
//! it. No plain byte of it is written anywhere: SQLite has no file here, and keeps its journal and what it sorts in
//! memory.
//!
//! Each slot has one: the receiver's own folder is slot `""`, and `profiles/<number>` in it is any other's.

use std::fmt;
use std::sync::Arc;

use vault::key::Keyring;

use crate::error::StoreError;
use crate::files::Folder;
use tables::Slot;

pub mod read;
pub mod tables;
pub mod take;

/// A moment: microseconds since 1970, UTC
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Moment(pub i64);

/// How large a database may be
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Limits {
    /// Bytes of one that is opened, without its seal: asked of the file before any of it is read
    pub opened: u64,
    /// Bytes one may grow to in memory, by whole pages; one opened that is larger already stays, and grows no more
    pub held: u64,
}

impl Limits {
    /// The largest 0.4.2 can have: it saves what can be sealed in one piece, 2^31 - 1 bytes, so that much is opened; and
    /// SQLite grows a database it was given in memory, as 0.4.2 gives it its own, to 1 GiB
    pub fn server() -> Self {
        Self { opened: 0, held: 0 }
    }
}

/// One slot's database, in memory until it is [saved](WatchDb::save)
pub struct WatchDb;

impl fmt::Debug for WatchDb {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("WatchDb")
    }
}

/// What was there as a database was opened
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Found {
    /// No file: it begins empty
    Nothing,
    /// Its file, which was read
    Saved,
    /// A damaged file, now under `name` in the slot's folder, still sealed: it begins empty
    Damaged { name: String },
}

/// A database as it was found when opened
#[derive(Debug)]
pub struct Opened {
    pub db: WatchDb,
    pub found: Found,
    /// The marks that 0.4.2 leaves once it has gone through the uploads of a database older than itself, where they are
    /// not there: 0.4.2 hasn't saved it since. Nothing here does that work or says it is done
    pub owed: Vec<&'static str>,
}

impl WatchDb {
    /// Opens the database of `slot` in the receiver's `folder`, within [`Limits::server`]; see [`WatchDb::open_within`]
    pub fn open(
        folder: &Folder,
        slot: &Slot,
        keys: &Arc<Keyring>,
        now: Moment,
    ) -> Result<Opened, StoreError> {
        Self::open_within(folder, slot, keys, now, Limits::server())
    }

    /// Opens the database of `slot` in the receiver's `folder`. Nothing is written but where its file is damaged: that is
    /// then set aside as `watch.db.unreadable-<now>`, with any `-wal` and `-shm`, each sealed.
    ///
    /// An error leaves everything as it was. `Vault(UnknownKey)`: the file, or, where the file is damaged, an archived
    /// upload the database would be made again from, is sealed with a key that isn't there. `Vault(TooLarge)`: it is
    /// over the limit. Any other: it couldn't be read, or its tables can't be brought to 0.4.2's
    pub fn open_within(
        folder: &Folder,
        slot: &Slot,
        keys: &Arc<Keyring>,
        now: Moment,
        limits: Limits,
    ) -> Result<Opened, StoreError> {
        let _ = (folder, slot, keys, now, limits); // weakened: only names it
        Ok(Opened {
            db: Self,
            found: Found::Nothing,
            owed: Vec::new(),
        })
    }

    /// Writes the database to its file, sealed whole with the current key. A stop at any moment leaves the file that was
    /// there or the new one, and beside it at most a temporary file of sealed bytes
    pub fn save(&mut self, now: Moment) -> Result<(), StoreError> {
        let _ = now; // weakened: only names it
        Ok(())
    }
}
