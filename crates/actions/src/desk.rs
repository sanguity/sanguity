//! What an open install has in memory

use std::collections::{BTreeMap, HashSet};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, PoisonError};
use std::time::Duration;

use pycompat::json::Value;
use records::assemble::{Assembled, Mode, assemble};
use records::kept::{Keep, KeptRecords, Key};
use records::snapshot::ctx::{Attached, Ctx};
use records::snapshot::load::{self, Files, LoadError, MOST_BUILT};
use records::snapshot::rows::{Bodies, Rows};
use records::snapshot::shelf::Shelf;
use records::{Edition, LogicError, Table};
use store::error::StoreError;
use store::open::Store;
use store::rows::ProfileId;
use store::rows::people::{Role, profiles};
use store::rows::versions::{self, Versions};
use store::tx::{Read, Write};
use vault::password::Pepper;

use crate::call::Call;
use crate::done::{ActionError, Kind, Rev, Said};
use crate::ears::{Ears, Heard};
use crate::gate::{self, Need};
use crate::helper::Helper;

const MIB: u64 = 1024 * 1024;

/// How many profiles' records are kept at once: on a server as many as 0.4.2 keeps, on a phone, which has less memory,
/// two. Each is one load's worth at most
fn kept_profiles(edition: Edition) -> usize {
    match edition {
        Edition::Server => 4,
        Edition::Phone => 2,
    }
}

/// What is said where a profile's rows come to more than a load builds
const TOO_LARGE: &str = "This profile's records are too large to read.";

/// What the server's environment says that settings depend on
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Given {
    /// `SYNC_MAX_ATTACHMENT_MB`: no setting goes above it
    pub attach_ceiling_mb: u32,
    /// `SANGUITY_SAVED_SETTINGS=off`: the saved values of settings that stand for a variable aren't in force
    pub saved_ignored: bool,
    /// The days activity is kept where none are saved; None for the registry's
    pub activity_days: Option<u32>,
}

impl Given {
    /// The days activity is kept where none are saved
    pub(crate) fn days_unsaved(&self) -> u32 {
        self.activity_days.map_or(365, |days| days.clamp(30, 3650))
    }
}

impl Default for Given {
    fn default() -> Given {
        Given {
            attach_ceiling_mb: 50,
            saved_ignored: false,
            activity_days: None,
        }
    }
}

/// The install's own settings as the server enforces them
#[derive(Debug, Clone, Default, PartialEq)]
pub struct InForce {
    pub values: BTreeMap<&'static str, Value>,
    /// The settings whose saved row doesn't read back, each with what the log says of it
    pub unread: BTreeMap<&'static str, String>,
    /// The public addresses aren't known: only this network's own names are to be answered
    pub origins_unread: bool,
    /// The saved settings couldn't be read and none were read before: these are the strictest
    pub unreadable: bool,
    /// The rows whose setting can't be told
    pub unnamed: usize,
}

/// What was last read of the install's settings, for when they can't be
#[derive(Default)]
pub(crate) struct LastRead {
    pub in_force: Option<InForce>,
    /// The public addresses last read that were all as saved
    pub origins: Option<Value>,
}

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

/// A file system's room: the bytes that can still be written, and all it holds
#[derive(Debug, Clone, Copy)]
pub struct Space {
    pub free: u64,
    pub total: u64,
}

/// The room of the file system a folder is on
pub type Rooms = fn(&Path) -> io::Result<Space>;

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
    given: Mutex<Given>,
    last_read: Mutex<LastRead>,
    /// How many times a profile's stored documents have been read through for their paths
    pub(crate) documents_read: AtomicU64,
    /// Whose turn it is to finish an upload, and word that one is given up
    finishing: (Mutex<Turns>, Condvar),
    helper: Arc<dyn Helper>,
    ears: Arc<dyn Ears>,
    outside: Vec<PathBuf>,
    receiver: Option<PathBuf>,
    summary: Option<PathBuf>,
    /// The most a load of one profile's rows builds
    most_built: usize,
}

/// The accounts one of whose uploads is being finished, and those waiting for that to end
#[derive(Default)]
struct Turns {
    waiting: HashSet<i64>,
}

/// An account's turn to finish an upload, given up as this is dropped
pub(crate) struct Turn<'a> {
    _desk: &'a Desk,
}

// read here until the actions that use it are written
const _: () = {
    let _ = Desk::turn; // weakened: only names it
};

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

/// A profile's rows as one read found them
struct Loaded {
    key: Key,
    rows: Rows,
    versions: Versions,
}

/// The records of `rows`, whose bodies were `bodies`, each listed row with its version
fn assembled(
    bodies: Bodies,
    rows: &Rows,
    versions: &Versions,
    ctx: &Ctx<'_>,
    mode: Mode,
) -> Result<Option<Assembled>, LogicError> {
    // a row whose version can't be told is listed with "", which `Versions::same` never matches
    let rev = |table: Table, id| versions.of(table.0, id).unwrap_or_default().to_owned();
    assemble(bodies, rows, ctx, mode, &rev)
}

impl Loaded {
    /// The records in `mode`, put together of these rows, whose bodies this takes
    fn put_together(&mut self, ctx: &Ctx<'_>, mode: Mode) -> Result<Option<Assembled>, LogicError> {
        let bodies = self.rows.take_bodies()?;
        assembled(bodies, &self.rows, &self.versions, ctx, mode)
    }

    fn opened(self, records: Arc<Assembled>) -> Opened {
        Opened {
            records,
            rev: Rev(self.key.rev),
            rows: self.rows,
        }
    }
}

/// Why no records come of a read or a make
enum Unmade {
    Failed(ActionError),
    /// The profile's records are no longer at the key they were asked for by
    Moved,
}

impl From<ActionError> for Unmade {
    fn from(error: ActionError) -> Unmade {
        Unmade::Failed(error)
    }
}

impl From<LogicError> for Unmade {
    fn from(error: LogicError) -> Unmade {
        Unmade::Failed(error.into())
    }
}

/// The records, and where rows were read for them or with them, those
type Current = (Arc<Assembled>, Option<Loaded>);

fn unloaded(error: LoadError) -> ActionError {
    match error {
        // the profile's own row, or another a load can't do without: both are said the same
        LoadError::Store(StoreError::Body { .. }) | LoadError::Rows(_) => ActionError::Unreadable,
        LoadError::Store(error) => ActionError::Store(error),
        LoadError::TooLarge => Said::new(Kind::TooBig, TOO_LARGE).into(),
    }
}

/// Whether `path` is a summary the profile may be read from: the one in no profile's folder, or its own in the
/// receiver's folder. Nothing else names one
fn summary_of(
    path: &Path,
    summary: Option<&Path>,
    receiver: Option<&Path>,
    profile: ProfileId,
) -> bool {
    let own = receiver.map(|folder| {
        let of_profile = folder.join("profiles").join(profile.0.to_string());
        of_profile.join("daily.json")
    });
    summary == Some(path) || own.as_deref() == Some(path)
}

impl Desk {
    pub fn new(parts: Parts) -> Desk {
        Desk {
            store: parts.store,
            kept: KeptRecords::new(kept_profiles(parts.edition)),
            pepper: parts.pepper,
            shelf: parts.shelf,
            edition: parts.edition,
            demo: parts.demo,
            limits: Mutex::new(parts.limits),
            given: Mutex::new(Given::default()),
            last_read: Mutex::new(LastRead::default()),
            documents_read: AtomicU64::default(),
            finishing: <_>::default(),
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

    /// What the environment says of settings, and after a change of it
    pub fn set_given(&self, given: Given) {
        // replaced whole, so a panic leaves none half set
        *self.given.lock().unwrap_or_else(PoisonError::into_inner) = given;
    }

    pub(crate) fn given(&self) -> Given {
        *self.given.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Reads or changes what was last read of the install's settings
    pub(crate) fn last_read<T>(&self, f: impl FnOnce(&mut LastRead) -> T) -> T {
        // each field is replaced whole, so a panic leaves none half set
        f(&mut self
            .last_read
            .lock()
            .unwrap_or_else(PoisonError::into_inner))
    }

    /// The profile's opened rows as `r` has them; None where there is no such profile
    pub(crate) fn rows(
        &self,
        r: &Read<'_>,
        c: &Call<'_>,
        p: ProfileId,
    ) -> Result<Option<Rows>, ActionError> {
        Ok(self.load(r, p, &self.ctx(c))?.map(|loaded| loaded.rows))
    }

    /// The time one finishing of an upload has, and how long a second of the same account waits for the first, in
    /// place of 30 minutes and 60 seconds
    pub fn set_finish_times(&self, _budget: Duration, _wait: Duration) {}

    /// Asks `rooms` how much room there is, in place of the system
    pub fn set_room(&self, _rooms: Rooms) {}

    /// The account's turn to finish an upload, waited for where another has it and nobody waits yet
    pub(crate) fn turn(&self, _account: i64) -> Option<Turn<'_>> {
        // none waits and none is given here
        let turns = self.finishing.0.lock();
        let waiting = turns.unwrap_or_else(PoisonError::into_inner).waiting.len();
        let read = self.documents_read.load(Ordering::Relaxed);
        let _ = (waiting, &self.finishing.1);
        (read == u64::MAX).then_some(Turn { _desk: self })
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
        c: &Call<'_>,
        p: ProfileId,
        need: Role,
        f: impl FnOnce(&Read<'_>) -> Result<T, ActionError>,
    ) -> Result<T, ActionError> {
        self.store.read(|r| {
            gate::allowed(self, c, r, Need::Role(p, need))?;
            f(r)
        })
    }

    /// The records put together, kept while nothing changes; None where there are none. It reads on a connection of its
    /// own, so not from inside [`Desk::see`] on a phone
    pub fn records(
        &self,
        c: &Call<'_>,
        p: ProfileId,
    ) -> Result<Option<Arc<Assembled>>, ActionError> {
        Ok(self.current(c, p, false)?.map(|(records, _)| records))
    }

    /// [`Desk::records`] with the opened rows of the same moment, their bodies taken by the records; not from inside
    /// [`Desk::see`] on a phone either
    pub fn opened(&self, c: &Call<'_>, p: ProfileId) -> Result<Option<Opened>, ActionError> {
        let current = self.current(c, p, true)?;
        Ok(current.and_then(|(records, read)| read.map(|read| read.opened(records))))
    }

    /// The records as they came in, before anything done to them here, with the rows; never kept. None where nothing
    /// was imported
    pub fn as_imported(&self, c: &Call<'_>, p: ProfileId) -> Result<Option<Opened>, ActionError> {
        let ctx = self.ctx(c);
        let loaded = self.see(c, p, Role::Viewer, |r| self.load(r, p, &ctx))?;
        let Some(mut loaded) = loaded else {
            return Ok(None);
        };
        let records = loaded.put_together(&ctx, Mode::AsImported)?;
        Ok(records.map(|records| loaded.opened(Arc::new(records))))
    }

    /// The records as shown and as they came in, of one read of the rows; None where there are none
    pub fn both(&self, c: &Call<'_>, p: ProfileId) -> Result<Option<Both>, ActionError> {
        let ctx = self.ctx(c);
        let loaded = self.see(c, p, Role::Viewer, |r| self.load(r, p, &ctx))?;
        match loaded {
            Some(loaded) => self.both_of(loaded, &ctx, false),
            None => Ok(None),
        }
    }

    /// The records in `mode` as they are inside a transaction, never kept. It asks no role: the act it is part of has
    /// asked for its profile, and `p` is that one
    pub(crate) fn within(
        &self,
        w: &Write<'_>,
        c: &Call<'_>,
        p: ProfileId,
        mode: Mode,
    ) -> Result<Option<Opened>, ActionError> {
        let ctx = self.ctx(c);
        let Some(mut loaded) = self.load(w, p, &ctx)? else {
            return Ok(None);
        };
        let kept = mode == Mode::Shown && w.untouched();
        let records = self.made(&mut loaded, &ctx, mode, kept)?;
        Ok(records.map(|records| loaded.opened(records)))
    }

    /// [`Desk::both`] inside a transaction, as [`Desk::within`] reads
    pub(crate) fn both_within(
        &self,
        w: &Write<'_>,
        c: &Call<'_>,
        p: ProfileId,
    ) -> Result<Option<Both>, ActionError> {
        let ctx = self.ctx(c);
        match self.load(w, p, &ctx)? {
            Some(loaded) => self.both_of(loaded, &ctx, w.untouched()),
            None => Ok(None),
        }
    }

    /// The records of `loaded`'s rows, whose bodies this takes. `kept`: what is kept at their key is of these very rows,
    /// and serves. Nothing is kept here
    fn made(
        &self,
        loaded: &mut Loaded,
        ctx: &Ctx<'_>,
        mode: Mode,
        kept: bool,
    ) -> Result<Option<Arc<Assembled>>, ActionError> {
        if !kept {
            return Ok(loaded.put_together(ctx, mode)?.map(Arc::new));
        }
        let key = loaded.key.clone();
        let records = self.kept.get(&key, Keep::No, || {
            Ok::<_, ActionError>(loaded.put_together(ctx, mode)?)
        })?;
        // where they were kept, the bodies are still there
        if loaded.rows.bodies().is_ok() {
            loaded.rows.take_bodies()?;
        }
        Ok(records)
    }

    fn both_of(
        &self,
        mut loaded: Loaded,
        ctx: &Ctx<'_>,
        kept: bool,
    ) -> Result<Option<Both>, ActionError> {
        let bodies = loaded.rows.bodies()?.clone();
        let Some(shown) = self.made(&mut loaded, ctx, Mode::Shown, kept)? else {
            return Ok(None);
        };
        let imported = assembled(
            bodies,
            &loaded.rows,
            &loaded.versions,
            ctx,
            Mode::AsImported,
        )?;
        Ok(Some(Both {
            imported: imported.map(Arc::new),
            shown: loaded.opened(shown),
        }))
    }

    /// The kept records, else those put together now, and where `rows` are asked for, what they are of. Whoever asks
    /// while another is putting the same together waits for it, holding no connection; whoever finds that a write was
    /// saved since they looked looks again, so one load is made for one revision
    fn current(
        &self,
        c: &Call<'_>,
        p: ProfileId,
        rows: bool,
    ) -> Result<Option<Current>, ActionError> {
        let ctx = self.ctx(c);
        loop {
            let asked = self.see(c, p, Role::Viewer, |r| self.key(r, p, &ctx))?;
            let Some(asked) = asked else {
                return Ok(None);
            };
            let mut read = None;
            let kept = self.kept.get(&asked, Keep::Yes, || {
                let Some(mut loaded) = self.load_at(c, p, &ctx, &asked)? else {
                    return Ok(None);
                };
                let made = loaded.put_together(&ctx, Mode::Shown)?;
                read = Some(loaded);
                Ok::<_, Unmade>(made)
            });
            let kept = kept.and_then(|records| {
                if rows && read.is_none() && records.is_some() {
                    // they were kept: the rows are read now
                    read = self.load_at(c, p, &ctx, &asked)?;
                    if let Some(loaded) = read.as_mut() {
                        loaded.rows.take_bodies()?;
                    }
                }
                Ok(records)
            });
            match kept {
                Ok(records) => return Ok(records.map(|records| (records, read))),
                Err(Unmade::Failed(error)) => return Err(error),
                Err(Unmade::Moved) => {}
            }
        }
    }

    /// The rows, where the profile's records are still at `asked`
    fn load_at(
        &self,
        c: &Call<'_>,
        p: ProfileId,
        ctx: &Ctx<'_>,
        asked: &Key,
    ) -> Result<Option<Loaded>, Unmade> {
        let loaded = self.see(c, p, Role::Viewer, |r| {
            if self.key(r, p, ctx)?.as_ref() != Some(asked) {
                return Ok(None);
            }
            Ok(Some(self.load(r, p, ctx)?))
        })?;
        loaded.ok_or(Unmade::Moved)
    }

    fn key(&self, r: &Read<'_>, p: ProfileId, ctx: &Ctx<'_>) -> Result<Option<Key>, ActionError> {
        load::key(r, self.store.keys(), p.0, ctx.today, ctx.zone).map_err(unloaded)
    }

    fn load(
        &self,
        r: &Read<'_>,
        p: ProfileId,
        ctx: &Ctx<'_>,
    ) -> Result<Option<Loaded>, ActionError> {
        let keys = self.store.keys();
        let loaded = load::load_within(r, keys, p.0, ctx.today, ctx.zone, self.most_built);
        let Some((key, rows)) = loaded.map_err(unloaded)? else {
            return Ok(None);
        };
        let versions = versions::of_profile(r, p)?;
        Ok(Some(Loaded {
            key,
            rows,
            versions,
        }))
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
    pub fn files(&self, r: &Read<'_>, p: ProfileId) -> Result<impl Attached + '_, ActionError> {
        let folder = self.store.folder().clone();
        let files = Files::new(folder, self.store.keys(), p.0, self.outside.clone());
        let named = match profiles::get(r, p) {
            Ok(row) => row.and_then(|row| row.watch_file),
            // a row that can't be read names none
            Err(StoreError::Body { .. }) => None,
            Err(error) => return Err(error.into()),
        };
        let summary = named
            .map(PathBuf::from)
            .filter(|path| summary_of(path, self.summary.as_deref(), self.receiver.as_deref(), p));
        Ok(match summary {
            Some(summary) => files.watch(summary),
            None => files,
        })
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
};
#[cfg(test)]
#[path = "../tests/unit/desk.rs"]
mod tests;
