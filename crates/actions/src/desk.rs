//! What an open install has in memory

use std::io;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, PoisonError};

use records::assemble::{Assembled, Mode};
use records::kept::KeptRecords;
use records::snapshot::ctx::{Attached, Ctx, FileError, FileRef, Listing};
use records::snapshot::load::{LoadError, MOST_BUILT};
use records::snapshot::rows::Rows;
use records::snapshot::shelf::Shelf;
use records::Edition;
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
    /// The folder the receiver writes the summaries in: a profile's is `profiles/<id>/daily.json` there
    pub receiver: Option<PathBuf>,
    /// The summary that is in no profile's folder there (0.4.2's `SANGUITY_WATCH_FILE`), which is read for every profile
    /// whose row names it, as 0.4.2 reads it
    pub summary: Option<PathBuf>,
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
    summary: Option<PathBuf>,
    /// The most a load of one profile's rows builds
    most_built: usize,
}

/// The records and the opened rows of one moment
pub struct Opened {
    pub records: Arc<Assembled>,
    pub rows: Rows,
    pub rev: Rev,
}

/// The records as shown and as they came in, of one moment
pub struct Both {
    pub shown: Opened,
    /// None where nothing was imported
    pub imported: Option<Arc<Assembled>>,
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

fn unloaded(_error: LoadError) -> ActionError {
    ActionError::Unreadable
}

impl Desk {
    pub fn new(parts: Parts) -> Desk {
        Desk {
            store: parts.store,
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
            summary: parts.summary,
            most_built: MOST_BUILT,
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

    /// Reads with the role asked first; one snapshot from first row to last. It holds a connection while `f` runs, so
    /// on a phone, which has one reader, `f` asks for no records: that is `Busy`
    pub fn see<T>(
        &self,
        _c: &Call<'_>,
        _p: ProfileId,
        _need: Role,
        _f: impl FnOnce(&Read<'_>) -> Result<T, ActionError>,
    ) -> Result<T, ActionError> {
        later()
    }

    /// The records put together, kept while nothing changes; None where there are none. It reads on a connection of its
    /// own, so not from inside [`Desk::see`] on a phone
    pub fn records(
        &self,
        _c: &Call<'_>,
        _p: ProfileId,
    ) -> Result<Option<Arc<Assembled>>, ActionError> {
        Ok(None)
    }

    /// [`Desk::records`] with the opened rows of the same moment, their bodies taken by the records; not from inside
    /// [`Desk::see`] on a phone either
    pub fn opened(&self, _c: &Call<'_>, _p: ProfileId) -> Result<Option<Opened>, ActionError> {
        Ok(None)
    }

    /// The records as they came in, before anything done to them here, with the rows; never kept. None where nothing
    /// was imported
    pub fn as_imported(
        &self,
        _c: &Call<'_>,
        _p: ProfileId,
    ) -> Result<Option<Opened>, ActionError> {
        Ok(None)
    }

    /// The records as shown and as they came in, of one read of the rows; None where there are none
    pub fn both(&self, _c: &Call<'_>, _p: ProfileId) -> Result<Option<Both>, ActionError> {
        Ok(None)
    }

    /// The records in `mode` as they are inside a transaction, never kept. It asks no role: the act it is part of has
    /// asked for its profile, and `p` is that one
    pub(crate) fn within(
        &self,
        _w: &Write<'_>,
        _c: &Call<'_>,
        _p: ProfileId,
        _mode: Mode,
    ) -> Result<Option<Opened>, ActionError> {
        Ok(None)
    }

    /// [`Desk::both`] inside a transaction, as [`Desk::within`] reads
    pub(crate) fn both_within(
        &self,
        _w: &Write<'_>,
        _c: &Call<'_>,
        _p: ProfileId,
    ) -> Result<Option<Both>, ActionError> {
        Ok(None)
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

    /// A profile's files, its receiver's summary named as `r` has it. It asks no role: `r` is [`Desk::see`]'s, or a
    /// write's
    pub fn files(&self, _r: &Read<'_>, _p: ProfileId) -> Result<impl Attached + '_, ActionError> {
        Ok(NoFiles)
    }

    /// Drops what is kept of a profile: after the save of what the caller itself wrote of its rows, never inside the
    /// write, where another would keep the old records again
    pub fn forget(&self, p: ProfileId) {
        self.kept.forget(p.0);
    }

    /// Drops what is kept of every profile, after the save, never inside the write: after anything that replaced the
    /// database under an open desk, and after a change that the records are made of and that raises no profile's
    /// revision: a person's or the install's time zone; an account removed or renamed; a lab name matched for every
    /// profile, and the undo of that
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
    let _ = (Desk::within, Desk::both_within); // weakened: only names it
    let _ = Desk::helper; // weakened: only names it
    let _ = Desk::limits; // weakened: only names it
    let _ = unloaded;
};
const _: fn(&Desk) = |d| {
    let _ = (&d.outside, &d.receiver, &d.summary, d.most_built); // weakened: only names them
};
#[cfg(test)]
#[path = "../tests/unit/desk.rs"]
mod tests;
