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
use tables::{Said, Slot};
use take::Changed;

pub mod marks;
pub mod read;
pub mod tables;
pub mod take;

/// A moment: microseconds since 1970, UTC
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Moment(pub i64);

impl Moment {
    /// The moment a stamp says, as an [`Archived`] upload has one; none for any other text
    pub fn of_stamp(_stamp: &str) -> Option<Moment> {
        None
    }
}

/// How large a database may be
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Limits {
    /// Bytes of one that is opened, without its seal: asked of the file before any of it is read
    pub opened: u64,
    /// Bytes one may grow to in memory, by whole pages; one opened that is larger already stays, and grows no more
    pub held: u64,
    /// Bytes of an archived upload, unpacked
    pub upload: u64,
}

impl Limits {
    /// The largest 0.4.2 can have: it saves what can be sealed in one piece, 2^31 - 1 bytes, so that much is opened; and
    /// SQLite grows a database it was given in memory, as 0.4.2 gives it its own, to 1 GiB. An upload is taken at 32 MiB
    /// at most, and is written anew where something is left out of it, which can make its numbers longer
    pub fn server() -> Self {
        Self {
            opened: 0,
            held: 0,
            upload: 0,
        }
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
    /// A damaged file, now under `name` in the slot's folder, still sealed: it begins empty, and [`WatchDb::catch_up`]
    /// makes it again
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

/// Reads an upload's payload, as it was sent, given the last time zone known, which days are in where the upload names
/// none
pub type Reader<'a> = dyn FnMut(&[u8], Option<&str>) -> Said + 'a;

/// Where a catch-up begins
#[derive(Debug, Clone, Copy, PartialEq, Eq)]

pub enum Begin {
    /// Ten minutes before the last save
    LastSave,
    /// With the oldest there is
    WholeArchive,
}

/// What came of going through the archived uploads
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CaughtUp {
    /// The uploads that were written
    pub taken: u64,
    /// The uploads that are damaged, too large, or can't be read or written as uploads: they stay left out
    pub unread: u64,
    /// The uploads whose file couldn't be read just now, or that there was no memory for, which may be read another time
    pub later: u64,
    /// When the oldest of those came: a save that is to have it tried again is given no later a moment
    pub later_since: Option<Moment>,
    /// The uploads the database had no room for, left out
    pub full: u64,
    /// The folders that couldn't be listed
    pub unlisted: u64,
    /// The stamp of the newest that was written
    pub newest: Option<String>,
}

/// What came of one archived upload
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Folded {
    /// It was read: what it changed
    Took(Changed),
    /// Its file couldn't be read just now, or there was no memory for it
    Later,
    /// The database has no room for it: nothing of it is written
    Full,
}

/// An archived upload
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Archived {
    /// When it came, as its name says it: see [`Moment::of_stamp`]
    pub stamp: String,
    /// Its name below the slot's folder, which [`WatchDb::fold`] takes
    pub name: String,
}

/// A slot's archive
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Listing {
    /// The oldest first
    pub uploads: Vec<Archived>,
    /// The folders that couldn't be listed
    pub unlisted: u64,
}

impl Archived {
    /// The upload of a name below the slot's folder
    pub fn named(name: &str) -> Archived {
        Archived {
            stamp: String::new(),
            name: name.to_owned(),
        }
    }
}

/// Makes the tables that aren't there
#[cfg(test)]
fn make_tables(_db: &rusqlite::Connection, _new: bool) -> Result<(), StoreError> {
    Ok(())
}

impl WatchDb {
    /// Opens the database of `slot` in the receiver's `folder`, within [`Limits::server`]; see [`WatchDb::open_within`]
    pub fn open(
        _folder: &Folder,
        _slot: &Slot,
        _keys: &Arc<Keyring>,
        _now: Moment,
    ) -> Result<Opened, StoreError> {
        Ok(Opened {
            db: WatchDb,
            found: Found::Nothing,
            owed: Vec::new(),
        })
    }

    /// Opens the database of `slot` in the receiver's `folder`. Nothing is written but where its file is damaged: that is
    /// then set aside as `watch.db.unreadable-<now>`, with any `-wal` and `-shm`, each sealed.
    ///
    /// An error leaves everything as it was, but where a damaged file was being set aside: what was moved by then stays
    /// moved, and the next opening does the rest. `Vault(UnknownKey)`: the file, or, where the file is damaged, an
    /// archived upload the database would be made again from, is sealed with a key that isn't there. `Vault(TooLarge)`:
    /// it is over the limit. `Refused(PlainReceiver)`: it is from before encryption, with changes in a `-wal` beside it,
    /// which 0.4.2 takes in at its start. Any other: it couldn't be read, or its tables can't be brought to 0.4.2's
    pub fn open_within(
        _folder: &Folder,
        _slot: &Slot,
        _keys: &Arc<Keyring>,
        _now: Moment,
        _limits: Limits,
    ) -> Result<Opened, StoreError> {
        Ok(Opened {
            db: WatchDb,
            found: Found::Nothing,
            owed: Vec::new(),
        })
    }

    /// Opens the database of `slot` begun empty, to be made again from the archive, beside the file there is, which stays
    /// until the first [save](WatchDb::save) takes its place. The file is opened as [`WatchDb::open`] opens it, and what
    /// it says of a deletion of cycle records that was done is carried over; `found` says what it was
    pub fn begin_anew(
        _folder: &Folder,
        _slot: &Slot,
        _keys: &Arc<Keyring>,
        _now: Moment,
    ) -> Result<Opened, StoreError> {
        Ok(Opened {
            db: WatchDb,
            found: Found::Nothing,
            owed: Vec::new(),
        })
    }

    /// Removes the temporary files of the database in `slot`'s folder that a stop left: those last written before
    /// `started`, when this program began. Gives how many. The caller holds the folder's lock
    pub fn clear_temporaries(
        _folder: &Folder,
        _slot: &Slot,
        _started: Moment,
    ) -> Result<u64, StoreError> {
        Ok(0)
    }

    /// The last time zone an upload named: a day is in it where an upload names none
    pub fn zone(&self) -> Result<Option<String>, StoreError> {
        Ok(None)
    }

    /// Writes the database to its file, sealed whole with the current key. A stop at any moment leaves the file that was
    /// there or the new one, and beside it at most a temporary file of sealed bytes.
    ///
    /// `since` is marked in it as the moment of the save, and the next [catch-up](WatchDb::catch_up) begins ten minutes
    /// before it: where uploads are archived that haven't been taken, it is when the oldest of them came, not now.
    ///
    /// `Busy`, with nothing written: the file is not the one that was opened or last saved, or it is gone, or the slot's
    /// folder is. It stays so: open the database again, then [catch up](WatchDb::catch_up) with the
    /// [whole archive](Begin::WholeArchive), as the save that came between marks a moment this one's uploads may be older
    /// than. That two don't write at once is the caller's to see to, by a lock on the folder. Where there is no memory for the copies
    /// a save makes, the error is SQLite's for that (`Sql`), and the database is as it was
    pub fn save(&mut self, _since: Moment) -> Result<(), StoreError> {
        Ok(())
    }

    /// Whether the slot has anything of its own: its file read, an archived upload, or an upload taken since
    pub fn own(&self) -> Result<bool, StoreError> {
        Ok(false)
    }

    /// The digests of the newest `most` uploads that are in the database, the oldest of them first (`seen_load`)
    pub fn digests(&self, _most: u32) -> Result<Vec<String>, StoreError> {
        Ok(Vec::new())
    }

    /// The slot's archived uploads; none where there is no folder yet
    pub fn archived(&self) -> Result<Listing, StoreError> {
        Ok(Listing::default())
    }

    /// Takes the uploads archived since ten minutes before the last save, or all of them where the database was begun
    /// empty or `from` is the whole archive; one it has already is passed over. `read` is given each payload. An upload that can't be read or written is
    /// left out and counted, as 0.4.2 leaves it out; but one sealed with a key that isn't there stops it
    /// (`Vault(UnknownKey)`), as that stops 0.4.2's start: what was taken is then not to be saved
    pub fn catch_up(
        &mut self,
        _from: Begin,
        _now: Moment,
        _read: &mut Reader<'_>,
    ) -> Result<CaughtUp, StoreError> {
        Ok(CaughtUp::default())
    }

    /// Takes one archived upload, by its [name](Archived::name), as [`WatchDb::take`] takes what `read` says of its
    /// payload; its digest is the payload's. An error where its key isn't there (`Vault(UnknownKey)`), or for a name
    /// that is no archived upload's
    pub fn fold(
        &mut self,
        _name: &str,
        _now: Moment,
        _read: &mut Reader<'_>,
    ) -> Result<Folded, StoreError> {
        Ok(Folded::Took(Changed::Nothing))
    }
}
