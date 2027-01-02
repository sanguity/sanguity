//! What an open install has in memory

use std::io;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, PoisonError};

use records::Edition;
use records::assemble::Assembled;
use records::kept::KeptRecords;
use records::snapshot::ctx::{Attached, Ctx, FileError, FileRef, Listing};
use records::snapshot::rows::Rows;
use records::snapshot::shelf::Shelf;
use store::open::Store;
use store::rows::ProfileId;
use store::rows::people::Role;
use store::tx::{Read, Write};
use vault::password::Pepper;

use crate::call::Call;
use crate::done::{ActionError, Rev, later};
use crate::ears::{Ears, Heard};
use crate::helper::Helper;

const MIB: u64 = 1024 * 1024;

/// What one upload may hold
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UploadLimits {
    pub file_bytes: u64,
    /// Of all its files together, counted after unpacking
    pub total_bytes: u64,
    pub files: u64,
    /// How many times its packed size a file in a zip may be
    pub zip_ratio: u64,
}

impl UploadLimits {
    /// 0.4.2's, before anything is set
    pub fn of(edition: Edition) -> UploadLimits {
        let (file, total, files) = match edition {
            Edition::Server => (4096, 16384, 20000),
            Edition::Phone => (1000, 2000, 5000),
        };
        UploadLimits {
            file_bytes: file * MIB,
            total_bytes: total * MIB,
            files,
            zip_ratio: 200,
        }
    }
}

/// What a desk is made of
pub struct Parts {
    pub store: Store,
    pub pepper: Pepper,
    pub shelf: Shelf,
    pub edition: Edition,
    pub demo: bool,
    pub limits: UploadLimits,
    pub helper: Arc<dyn Helper>,
    pub ears: Arc<dyn Ears>,
    /// The folders outside the data folder that a path a row holds may lead into: the records folder, the build
    /// folder, an older install's `www/`. Never the receiver's
    pub outside: Vec<PathBuf>,
    /// The folder the receiver writes in, which holds every profile's: only a profile's own files there are read
    pub receiver: Option<PathBuf>,
}

/// One open install. The caller keeps it in an `Arc`, and drops it before a restore
pub struct Desk {
    store: Store,
    kept: KeptRecords,
    pepper: Pepper,
    shelf: Shelf,
    pub(crate) edition: Edition,
    pub(crate) demo: bool,
    limits: Mutex<UploadLimits>,
    helper: Arc<dyn Helper>,
    ears: Arc<dyn Ears>,
    outside: Vec<PathBuf>,
    receiver: Option<PathBuf>,
}

/// The records and the opened rows of one moment
pub struct Opened {
    pub records: Arc<Assembled>,
    pub rows: Rows,
    pub rev: Rev,
}

/// No file at all, until the desk opens them
struct NoFiles;

impl Attached for NoFiles {
    fn open(&self, _file: &FileRef) -> Result<Box<dyn io::Read + '_>, FileError> {
        Err(FileError::Unreadable)
    }

    fn exists(&self, _file: &FileRef) -> bool {
        false
    }

    fn list(&self, _folder: Listing) -> Result<Vec<Box<str>>, FileError> {
        Err(FileError::Unreadable)
    }

    fn same(&self, _a: &FileRef, _b: &FileRef) -> bool {
        false
    }
}

impl Desk {
    pub fn new(parts: Parts) -> Desk {
        Desk {
            store: parts.store,
            // one for each profile, as 0.4.2 keeps them
            kept: KeptRecords::new(usize::MAX),
            pepper: parts.pepper,
            shelf: parts.shelf,
            edition: parts.edition,
            demo: parts.demo,
            limits: Mutex::new(parts.limits),
            helper: parts.helper,
            ears: parts.ears,
            outside: parts.outside,
            receiver: parts.receiver,
        }
    }

    /// For the caller's own tables: sessions, feeds, links, runs
    pub fn store(&self) -> &Store {
        &self.store
    }

    /// After a change of the server's settings
    pub fn set_limits(&self, limits: UploadLimits) {
        // a limit is replaced whole, so a panic leaves none half set
        *self.limits.lock().unwrap_or_else(PoisonError::into_inner) = limits;
    }

    /// What reads a stranger's file
    pub(crate) fn helper(&self) -> &dyn Helper {
        &*self.helper
    }

    /// What one upload may hold now
    pub(crate) fn limits(&self) -> UploadLimits {
        *self.limits.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Reads with the role asked first; one snapshot from first row to last
    pub fn see<T>(
        &self,
        _c: &Call<'_>,
        _p: ProfileId,
        _need: Role,
        _f: impl FnOnce(&Read<'_>) -> Result<T, ActionError>,
    ) -> Result<T, ActionError> {
        later()
    }

    /// The records put together, kept while nothing changes; None where there are none
    pub fn records(
        &self,
        _c: &Call<'_>,
        _p: ProfileId,
    ) -> Result<Option<Arc<Assembled>>, ActionError> {
        later()
    }

    /// [`Desk::records`] with the opened rows of the same moment
    pub fn opened(&self, _c: &Call<'_>, _p: ProfileId) -> Result<Option<Opened>, ActionError> {
        later()
    }

    /// The records as they are inside a transaction, never kept
    pub(crate) fn within(
        &self,
        _w: &Write<'_>,
        _c: &Call<'_>,
        _p: ProfileId,
    ) -> Result<Option<Opened>, ActionError> {
        later()
    }

    /// What the rules are told besides the rows
    pub fn ctx<'a>(&'a self, c: &Call<'a>) -> Ctx<'a> {
        Ctx {
            now: c.now,
            today: c.day_in(c.zone),
            zone: c.zone,
            edition: self.edition,
            shelf: &self.shelf,
            pepper: &self.pepper,
        }
    }

    /// A profile's files
    pub fn files(&self, _p: ProfileId) -> impl Attached + '_ {
        NoFiles
    }

    /// Only for what the caller itself writes of a profile's rows
    pub fn forget(&self, p: ProfileId) {
        self.kept.forget(p.0);
    }

    /// After anything that replaced the database under an open desk
    pub fn forget_all(&self) {
        self.kept.forget_all();
    }
}

/// Says `what` to who listens once `w` is saved, and never otherwise
pub(crate) fn tell(d: &Desk, w: &Write<'_>, what: Heard) {
    let ears = Arc::clone(&d.ears);
    w.after_commit(move || ears.heard(what));
}

// read here until the actions that use them are written
const _: () = {
    let _ = Desk::within; // weakened: only names it
    let _ = Desk::helper; // weakened: only names it
    let _ = Desk::limits; // weakened: only names it
};
const _: fn(&Desk) = |d| {
    let _ = (&d.outside, &d.receiver); // weakened: only names them
};

#[cfg(test)]
#[path = "../tests/unit/desk.rs"]
mod tests;
