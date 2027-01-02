//! What an open install has in memory

use std::collections::{BTreeMap, HashMap, HashSet};
use std::io;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, PoisonError};
use std::time::Duration;

use pycompat::json::Value;
use records::assemble::{Assembled, Mode, assemble};
use records::kept::{Keep, KeptRecords, Key};
use records::meds::doses::Dose;
use records::snapshot::ctx::{Attached, Ctx};
use records::snapshot::load::{self, Files, LoadError, MOST_BUILT};
use records::snapshot::rows::{Bodies, Rows};
use records::snapshot::shelf::Shelf;
use records::{Edition, LogicError, Table};
use store::error::StoreError;
use store::files;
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

/// The most bytes of a photo before anything is set, as 0.4.2 has it
const PHOTO_MOST: u64 = 20 * MIB;

/// What is said where a profile's rows come to more than a load builds
pub(crate) const TOO_LARGE: &str = "This profile's records are too large to read.";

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
#[derive(Debug, Clone, Default)]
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
    /// They couldn't be read just now: these are the ones read before
    pub older: bool,
}

/// Equal where the same is in force, whether read just now or before
impl PartialEq for InForce {
    fn eq(&self, other: &InForce) -> bool {
        // every field is named, so that one added is decided on here
        let InForce {
            values,
            unread,
            origins_unread,
            unreadable,
            unnamed,
            older: _,
        } = self;
        *values == other.values
            && *unread == other.unread
            && *origins_unread == other.origins_unread
            && *unreadable == other.unreadable
            && *unnamed == other.unnamed
    }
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

/// What the system says there is
fn room_there(folder: &Path) -> io::Result<Space> {
    let found = rustix::fs::statvfs(folder)?;
    Ok(Space {
        free: found.f_bavail.saturating_mul(found.f_frsize),
        total: found.f_blocks.saturating_mul(found.f_frsize),
    })
}

/// Whose a file on its way is: the account that sends it, the profile and the upload
pub(crate) type Arriving = (Option<i64>, i64, i64);

/// How long one finishing of an upload has, and how long another of the same account waits for it
#[derive(Clone, Copy)]
pub(crate) struct FinishTimes {
    pub budget: Duration,
    pub wait: Duration,
}

/// The accounts one of whose uploads is being finished, and those waiting for that to end
#[derive(Default)]
struct Turns {
    held: HashSet<i64>,
    waiting: HashSet<i64>,
}

/// An account's turn to finish an upload, given up as this is dropped
pub(crate) struct Turn<'a> {
    desk: &'a Desk,
    account: i64,
}

impl Drop for Turn<'_> {
    fn drop(&mut self) {
        let (accounts, done) = &self.desk.finishing;
        let mut held = accounts.lock().unwrap_or_else(PoisonError::into_inner);
        held.held.remove(&self.account);
        done.notify_all();
    }
}

/// An upload being added to or finished, until this is dropped
pub(crate) struct Working<'a> {
    desk: &'a Desk,
    of: (i64, i64),
}

impl Drop for Working<'_> {
    fn drop(&mut self) {
        let mut working = self
            .desk
            .working
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if let Some(often) = working.get_mut(&self.of) {
            *often = often.saturating_sub(1);
            if *often == 0 {
                working.remove(&self.of);
            }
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
    /// The folder the receiver keeps its own files in, `profiles/<slot>/` there (0.4.2's `SANGUITY_WATCH_STORE`), looked
    /// at for the numbers of profiles that are gone. None on a phone
    pub receiver_own: Option<PathBuf>,
    /// The summary that is in no profile's folder there (0.4.2's `SANGUITY_WATCH_FILE`), which is read for every profile
    /// whose row names it, as 0.4.2 reads it
    pub summary: Option<PathBuf>,
}

/// One open install. The caller keeps it in an `Arc`, and drops it before a restore
pub struct Desk {
    store: Store,
    kept: KeptRecords,
    pepper: Pepper,
    pub(crate) shelf: Shelf,
    pub(crate) edition: Edition,
    pub(crate) demo: bool,
    limits: Mutex<UploadLimits>,
    /// The most bytes of a photo
    photo_most: AtomicU64,
    given: Mutex<Given>,
    last_read: Mutex<LastRead>,
    rooms: Mutex<Rooms>,
    /// The bytes of the files being written into uploads now
    pub(crate) coming: Mutex<HashMap<Arriving, u64>>,
    times: Mutex<FinishTimes>,
    /// The uploads being added to or finished, by profile and number, and how often each
    working: Mutex<HashMap<(i64, i64), u32>>,
    /// How many times a profile's stored documents have been read through for their paths
    pub(crate) documents_read: AtomicU64,
    /// Whose turn it is to finish an upload, and word that one is given up
    finishing: (Mutex<Turns>, Condvar),
    helper: Arc<dyn Helper>,
    ears: Arc<dyn Ears>,
    outside: Vec<PathBuf>,
    receiver: Option<PathBuf>,
    receiver_own: Option<PathBuf>,
    summary: Option<PathBuf>,
    /// The most a load of one profile's rows builds
    pub(crate) most_built: usize,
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

/// Whether the two name one file by the letters of their paths, as `os.path.abspath` tidies them: from the folder the
/// program is in, `.`, `..` and doubled separators taken out, no link followed and the disk not looked at. An empty
/// path names nothing
pub(crate) fn same_path(a: &Path, b: &Path) -> bool {
    let named = !a.as_os_str().is_empty() && !b.as_os_str().is_empty();
    named && tidied(a) == tidied(b)
}

/// How many slashes an absolute path begins with, as `posixpath.normpath` keeps them, and its names
fn tidied(path: &Path) -> (usize, Vec<Vec<u8>>) {
    // where the folder can't be told, relative paths are compared among themselves
    let here = std::env::current_dir().unwrap_or_default();
    let path = here.join(path);
    let bytes = path.as_os_str().as_bytes();
    let root = match bytes.iter().take_while(|byte| **byte == b'/').count() {
        2 => 2,
        slashes => slashes.min(1),
    };
    let mut names: Vec<Vec<u8>> = Vec::new();
    for name in bytes.split(|byte| *byte == b'/') {
        match name {
            b"" | b"." => {}
            b".." if names.last().is_some_and(|last| last != b"..") => {
                names.pop();
            }
            b".." if root > 0 => {}
            name => names.push(name.to_vec()),
        }
    }
    (root, names)
}

/// The summary that `path` names, where the profile may be read from it: the one in no profile's folder, or its own in
/// the receiver's folder, as this desk knows its path. Nothing else names one
fn summary_of(
    path: &Path,
    summary: Option<&Path>,
    receiver: Option<&Path>,
    profile: ProfileId,
) -> Option<PathBuf> {
    let own = receiver.map(|folder| {
        let of_profile = folder.join("profiles").join(profile.0.to_string());
        of_profile.join("daily.json")
    });
    let mut known = summary.into_iter().chain(own.as_deref());
    known
        .find(|known| same_path(path, known))
        .map(Path::to_path_buf)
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
            photo_most: AtomicU64::new(PHOTO_MOST),
            given: Mutex::new(Given::default()),
            last_read: Mutex::new(LastRead::default()),
            rooms: Mutex::new(room_there),
            coming: Mutex::default(),
            working: Mutex::default(),
            documents_read: AtomicU64::default(),
            times: Mutex::new(FinishTimes {
                budget: Duration::from_secs(30 * 60),
                wait: Duration::from_secs(60),
            }),
            finishing: <_>::default(),
            helper: parts.helper,
            ears: parts.ears,
            outside: parts.outside,
            receiver: parts.receiver,
            receiver_own: parts.receiver_own,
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

    /// After a change of the most a photo in the journal, or of an insurance card, may be, in bytes: never more than such
    /// a file is opened at
    pub fn set_photo_most(&self, bytes: u64) {
        let bytes = bytes.min(files::MOST_PHOTO);
        self.photo_most.store(bytes, Ordering::Relaxed);
    }

    /// The most bytes of a photo
    pub fn photo_most(&self) -> u64 {
        self.photo_most.load(Ordering::Relaxed)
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
    pub fn set_finish_times(&self, budget: Duration, wait: Duration) {
        let times = FinishTimes { budget, wait };
        *self.times.lock().unwrap_or_else(PoisonError::into_inner) = times;
    }

    pub(crate) fn finish_times(&self) -> FinishTimes {
        *self.times.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Marks the upload as being added to or finished until what is returned is dropped
    pub(crate) fn working(&self, p: i64, up: i64) -> Working<'_> {
        let mut working = self.working.lock().unwrap_or_else(PoisonError::into_inner);
        let often = working.entry((p, up)).or_insert(0);
        *often = often.saturating_add(1);
        Working {
            desk: self,
            of: (p, up),
        }
    }

    /// Runs `then` unless the upload is being added to or finished: neither begins while it runs
    pub(crate) fn unless_working<T>(&self, p: i64, up: i64, then: impl FnOnce() -> T) -> Option<T> {
        let working = self.working.lock().unwrap_or_else(PoisonError::into_inner);
        (!working.contains_key(&(p, up))).then(then)
    }

    /// The account's turn to finish an upload. Where one of its own is going on, one more waits for it; None for a
    /// further one at once, and for the waiting one where that one isn't done in time
    pub(crate) fn turn(&self, account: i64) -> Option<Turn<'_>> {
        let (turns, done) = &self.finishing;
        let wait = self.finish_times().wait;
        let mut turns = turns.lock().unwrap_or_else(PoisonError::into_inner);
        if turns.held.contains(&account) {
            if !turns.waiting.insert(account) {
                return None;
            }
            turns = done
                .wait_timeout_while(turns, wait, |turns| turns.held.contains(&account))
                .unwrap_or_else(PoisonError::into_inner)
                .0;
            turns.waiting.remove(&account);
        }
        turns.held.insert(account).then(|| Turn {
            desk: self,
            account,
        })
    }

    /// Asks `rooms` how much room there is, in place of the system
    pub fn set_room(&self, rooms: Rooms) {
        *self.rooms.lock().unwrap_or_else(PoisonError::into_inner) = rooms;
    }

    /// The room where the data folder is
    pub(crate) fn room(&self) -> io::Result<Space> {
        let rooms = *self.rooms.lock().unwrap_or_else(PoisonError::into_inner);
        rooms(self.store.folder().data())
    }

    /// For the keyed hashes rows are found by
    pub(crate) fn pepper(&self) -> &Pepper {
        &self.pepper
    }

    /// The summary that is in no profile's folder
    pub(crate) fn summary(&self) -> Option<&Path> {
        self.summary.as_deref()
    }

    /// The folder the receiver writes the summaries in
    pub(crate) fn receiver(&self) -> Option<&Path> {
        self.receiver.as_deref()
    }

    /// The folder the receiver keeps its own files in
    pub(crate) fn receiver_own(&self) -> Option<&Path> {
        self.receiver_own.as_deref()
    }

    /// The profile's opened rows of `tables` alone, as `r` has them
    pub(crate) fn rows_of(
        &self,
        r: &Read<'_>,
        p: ProfileId,
        tables: &[&str],
    ) -> Result<Rows, ActionError> {
        load::part(r, self.store.keys(), p.0, tables, self.most_built).map_err(unloaded)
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

    /// [`Desk::within`] as shown, without what only hangs on a medication: its schedules, doses and supply settings, and
    /// the journal. One of those rows that can't be read is then no reason to refuse (0.4.2's `marks=False`). Where the
    /// whole records are kept, those are given, which say the same of the medications
    pub(crate) fn within_unmarked(
        &self,
        w: &Write<'_>,
        c: &Call<'_>,
        p: ProfileId,
    ) -> Result<Option<Opened>, ActionError> {
        let ctx = self.ctx(c);
        let Some(mut loaded) = self.load(w, p, &ctx)? else {
            return Ok(None);
        };
        loaded.rows.med_reminders.clear();
        loaded.rows.med_doses.clear();
        loaded.rows.med_supply.clear();
        loaded.rows.journal.clear();
        let records = self.made(&mut loaded, &ctx, Mode::Shown, w.untouched())?;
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

    pub(crate) fn key(
        &self,
        r: &Read<'_>,
        p: ProfileId,
        ctx: &Ctx<'_>,
    ) -> Result<Option<Key>, ActionError> {
        load::key(r, self.store.keys(), p.0, ctx.today, ctx.zone).map_err(unloaded)
    }

    /// The profile's rows of `tables` alone, as a load has them
    pub(crate) fn part(
        &self,
        r: &Read<'_>,
        p: ProfileId,
        tables: &[&str],
    ) -> Result<Rows, ActionError> {
        load::part(r, self.store.keys(), p.0, tables, self.most_built).map_err(unloaded)
    }

    /// The records a write finds, before it has changed a row: those kept, else put together here, which needs the rows
    /// read. It asks no role, as [`Desk::within`]
    pub(crate) fn found(
        &self,
        w: &Write<'_>,
        c: &Call<'_>,
        p: ProfileId,
    ) -> Result<Option<Arc<Assembled>>, ActionError> {
        let ctx = self.ctx(c);
        let key = if w.untouched() {
            self.key(w, p, &ctx)?
        } else {
            None
        };
        let Some(key) = key else {
            return Ok(self.within(w, c, p, Mode::Shown)?.map(|o| o.records));
        };
        self.kept
            .get(&key, Keep::No, || match self.load(w, p, &ctx)? {
                Some(mut loaded) => Ok(loaded.put_together(&ctx, Mode::Shown)?),
                None => Ok(None),
            })
    }

    /// Whether the profile's records are kept at `key`
    pub(crate) fn keeps(&self, key: &Key) -> bool {
        self.kept.holds(key)
    }

    /// After the save of a change to the doses, which alone moved the records from `was` to `now`: what is kept of them
    /// has `doses` from now on, the rest of it shared
    pub(crate) fn dosed(&self, was: &Key, now: Key, doses: Vec<Dose>) {
        self.kept.doses(was, now, doses);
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
    /// write's. They are read after it too
    pub fn files<'a>(
        &'a self,
        r: &Read<'_>,
        p: ProfileId,
    ) -> Result<impl Attached + use<'a>, ActionError> {
        let folder = self.store.folder().clone();
        let files = Files::new(folder, self.store.keys(), p.0, self.outside.clone());
        let named = match profiles::get(r, p) {
            Ok(row) => row.and_then(|row| row.watch_file),
            // a row that can't be read names none
            Err(StoreError::Body { .. }) => None,
            Err(error) => return Err(error.into()),
        };
        let summary = named.map(PathBuf::from).and_then(|path| {
            summary_of(&path, self.summary.as_deref(), self.receiver.as_deref(), p)
        });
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
};
#[cfg(test)]
#[path = "../tests/unit/desk.rs"]
mod tests;
