//! A backup put in the place of what the data folder has.
//!
//! [`prepare`] reads the backup and makes its database ready in a new folder of the data folder, with nothing of
//! today's touched. [`Prepared::swap`] writes the note, moves today's data to that folder, writes the backup's files and
//! puts the database in place last. [`Swapped::finish`] writes the last of it and removes the note. A failure before
//! the database is in place puts today's data back; a stop leaves the note, for either program to put it back from.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs::{File, FileTimes};
use std::io::{ErrorKind, Write as _};
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, UNIX_EPOCH};

use pycompat::json::{self, Object, Style, Value};
use rusqlite::Connection;
use rusqlite::types::Value as Cell;
use vault::key::{KeyId, Keyring};
use vault::seal::{self, FIELD};
use zeroize::Zeroizing;

use crate::backup::check::{Problem, Trouble, intact, receivers, short, watch_file};
use crate::backup::create::is_sealed;
use crate::backup::manifest;
use crate::backup::names::{CONTENTS, DATABASE, MANIFEST, SERVER, WATCH};
use crate::backup::read::{Checked, hashed, walk, whole};
use crate::backup::{BackupError, Lacks, Now, Shortfall, Shown};
use crate::error::{Refusal, StoreError};
use crate::files::{self, Folder, Held, reached};
use crate::gate;
use crate::lock::Lock;
use crate::open::{self, Options, Theirs};
use crate::profiles;
use crate::reseal::{MARKS, PEPPER};
use crate::restore::RestoreError;
use crate::restore::journal::{
    self, HANDED, HANDED_NEW, JOURNAL, Journal, NOTE, NOTE_NEW, PutBack, REPLACES, RESTORING,
    Tidied, Unfinished, WATCH_LEFT, is_folder, renamed, unfinished_name,
};
use crate::rows::sealed_columns;
use crate::schema::{self, Strictness, VERSION, Version};
use crate::sealed::key_of;
use crate::tx::{self, Write};

/// The server's settings, by their name in the data folder and under `server/`
const SETTINGS: &str = "server-settings.json";
/// The most of the server's own files that is put back: settings, certificates and keys
const MOST_SERVER: usize = 24 << 20;
/// What a file takes on a disk is a whole number of these, about
const BLOCK: u64 = 4096;
/// Folders of one second's restores that are gone past for a new one
const TRIES: u32 = 50;
/// What the backup says of its install's off-site copies and an install restored from it doesn't take
/// (`offsite.UID_META`, `offsite.RECOVERY_META`): it is another writer there, and under no phrase of before
const NOT_TAKEN: [&str; 2] = ["offsite.uid", "offsite.recovery"];

/// What a restore is for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum How {
    /// The backup's records, with today's access where there is any
    KeepAccess,
    /// The way back from an update that is under way: all of it as it was
    Rollback,
}

/// What of the receiver's a backup gives back for one slot
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Slot {
    /// What the receiver had and the backup hasn't, or doesn't hand over: after the restore it has less than it had
    pub lacks: Shortfall,
    /// What was found wrong with its database, which is handed over all the same: but for one with something the
    /// receiver never makes, and one that couldn't be read or asked, which are left out. The backup still has it
    pub trouble: Option<Trouble>,
}

/// What a restore did, for its line in the activity log and the words a person reads
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Facts {
    /// The backup's name
    pub backup: Shown,
    /// Whether today's access was kept: not where the folder had no database
    pub kept: bool,
    /// Sessions of the backup's that were ended: everyone signs in again
    pub sessions: u64,
    /// The backup had a recovery phrase for off-site copies, which wasn't taken
    pub offsite_phrase: bool,
}

/// What became of the server's own files, by their names in the data folder
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ServerFiles {
    pub restored: Vec<Shown>,
    /// Those the data folder had already
    pub kept: Vec<Shown>,
    pub failed: Vec<Shown>,
}

/// A restore that is over
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Restored {
    pub facts: Facts,
    /// The folder, in the data folder, that what was replaced is in; none where nothing was
    pub aside: Option<String>,
    /// The folder, in the data folder, that the receiver's data was left in, with 0.4.2's `restore.json`
    pub watch: Option<String>,
    /// Some of it is sealed with a key that isn't the current one: no key may go before it is sealed again, as the next
    /// start does (`reseal`)
    pub needs_resealing: bool,
    /// None where the folder had a database, and so keeps its own
    pub server: Option<ServerFiles>,
    /// An `after_commit` closure of the last write panicked. What was written is saved
    pub hook_failed: bool,
    /// Names in the data folder that couldn't be tidied away once all was in place: the note, which the next start
    /// tidies ([`journal::tidy`]), and the folder aside where it has nothing in it
    pub untidy: Vec<String>,
}

/// One of the server's own files from a backup, by its name there; no bytes where it is too large to be one
type ServerFile = (String, Option<Vec<u8>>);

/// What a restore has made in the data folder, removed as this is dropped until the note says it is needed
struct Made {
    data: Held,
    /// Names in the data folder
    names: Vec<String>,
}

impl Drop for Made {
    fn drop(&mut self) {
        // what can't be removed holds nothing of today's, and `journal::kept` names it
        let gone = self.names.iter().all(|name| self.data.clear(name).is_ok());
        if gone && !self.names.is_empty() {
            self.data.sync();
        }
    }
}

/// A backup made ready beside today's data, of which nothing is touched. Dropped, it leaves nothing behind
#[must_use]
pub struct Prepared<'a> {
    made: Made,
    /// The data folder, with no link in its path
    path: PathBuf,
    backup: Checked<'a>,
    aside: String,
    /// The folder of that name, held since it was made
    beside: Held,
    /// The backup's database in it, open since it was written, until it is put in place: SQLite's locks on a file go as
    /// any handle on it is closed, so none is left by the time a connection has it
    database: Option<File>,
    /// The folder the receiver's data was left in, by its name and held, and its `restore.json` to come
    handed: Option<(String, Held, String)>,
    watch: BTreeMap<String, Slot>,
    earlier: PutBack,
    /// Bytes the backup's files take
    needs: u64,
    asked: Asked,
    /// For a restore's own lock, which is held for as long as this is
    _lock: &'a Lock,
}

impl fmt::Debug for Prepared<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Prepared")
    }
}

/// A backup in the place of today's data, with the note still there: [`Swapped::finish`] ends it, and where this is
/// dropped before, [`journal::put_back`] goes back
#[must_use]
pub struct Swapped<'a> {
    from: Prepared<'a>,
    note: Journal,
    /// The server's own files, where the folder had no database
    server: Option<Vec<ServerFile>>,
}

impl fmt::Debug for Swapped<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Swapped")
    }
}

/// What was found in the backup's database as it was made ready
struct Asked {
    facts: Facts,
    lacks: Lacks,
    mended: bool,
    made_again: Vec<&'static str>,
    needs_resealing: bool,
}

/// The keys that what a backup holds is sealed with
pub(crate) struct Keys<'k> {
    ring: &'k Keyring,
    /// The first thing under each key the ring lacks
    lacking: Vec<KeyId>,
    /// A second one under one of those: the ring isn't whole, and no start would take the folder (`reseal`)
    not_whole: bool,
    /// Something is under a key that isn't the current one
    older: bool,
}

impl<'k> Keys<'k> {
    pub(crate) fn new(ring: &'k Keyring) -> Self {
        Self {
            ring,
            lacking: Vec::new(),
            not_whole: false,
            older: false,
        }
    }

    fn saw(&mut self, id: KeyId) {
        if self.ring.get(id).next().is_some() {
            self.older |= self.ring.current().id() != id;
        } else if self.lacking.contains(&id) {
            self.not_whole = true;
        } else {
            self.lacking.push(id);
        }
    }

    /// A file by the first bytes of it, if `reseal` would look at it
    fn saw_file(&mut self, name: &str, head: &[u8]) {
        let (magic, rest) = head.split_at_checked(4).unwrap_or_default();
        let ours = name.starts_with("profiles/") || name.starts_with("build/");
        let passed = name.ends_with(".tmp") || name.contains("/.deleting-");
        if ours
            && !passed
            && is_sealed(magic)
            && let Some(id) = rest.first_chunk()
        {
            self.saw(KeyId(*id));
        }
    }
}

/// `json.dumps`'s text
fn dumped(value: Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    json::write(&value, style)
}

fn changed(name: &str) -> RestoreError {
    RestoreError::Backup(BackupError::Changed(Shown::new(name)))
}

/// What a failure to read the backup's database says of it, or the failure itself where it isn't the database's
fn unread(error: StoreError) -> RestoreError {
    match error {
        StoreError::TookTooLong => Problem::DatabaseTooSlow.into(),
        StoreError::Damaged | StoreError::Constraint | StoreError::Sql { .. } => {
            Problem::DatabaseUnreadable.into()
        }
        error => error.into(),
    }
}

/// Refused while the database has a journal to be played back: no restore moves one, and SQLite would play it into the
/// database that is put in its place
fn no_journal(data: &Held) -> Result<(), RestoreError> {
    match data.found(JOURNAL) {
        Ok(found) if !found.is_file() || found.len() > 0 => {
            Err(StoreError::from(Refusal::HotJournal).into())
        }
        Err(error) if error.kind() != ErrorKind::NotFound => Err(error.into()),
        _ => Ok(()),
    }
}

/// Refused while one of today's folders is on a file system of its own: a mounted one can't be moved, and is found out
/// only after others were
fn no_own_file_system(data: &Held) -> Result<(), RestoreError> {
    let here = data.found(".")?;
    let mut own = Vec::new();
    for name in CONTENTS {
        let apart = match data.found(name) {
            Ok(found) => found.is_folder() && !on_one(&found, &here),
            Err(error) if error.kind() == ErrorKind::NotFound => false,
            Err(error) => return Err(error.into()),
        };
        if apart {
            own.push(name);
        }
    }
    if own.is_empty() {
        return Ok(());
    }
    Err(RestoreError::OwnFileSystem(own))
}

fn on_one(found: &files::Found, here: &files::Found) -> bool {
    #[cfg(test)]
    if APART.get() {
        return false;
    }
    found.beside(here)
}

/// The names of today's that a restore would move
fn there(data: &Held) -> std::io::Result<Vec<&'static str>> {
    let mut found = Vec::new();
    for name in REPLACES {
        if data.has(name)? {
            found.push(name);
        }
    }
    Ok(found)
}

/// Whether there is a database here that a restore would replace: where one was stopped, whether it began with one
/// (`backup.todays_database`)
fn todays_database(data: &Held, said: &Unfinished) -> std::io::Result<bool> {
    match said {
        Unfinished::PutBack(note) if !note.done() && !journal::is_back(data, note) => {
            let aside =
                is_folder(data, note.aside()) && data.folder(note.aside())?.has(DATABASE)?;
            Ok(note.existed().contains(&DATABASE) && (aside || data.has(DATABASE)?))
        }
        _ => data.has(DATABASE),
    }
}

/// [`there`], with the `-wal` and `-shm` of a database that hasn't any: a command may open it until it is moved, and what
/// it then saves is in them. Said to be today's, either program leaves them when it puts a stop back
fn todays(data: &Held) -> std::io::Result<Vec<&'static str>> {
    let found = there(data)?;
    let has_database = found.contains(&DATABASE);
    let of_it = |name: &str| has_database && name.starts_with(DATABASE);
    let listed = REPLACES.into_iter();
    Ok(listed
        .filter(|name| found.contains(name) || of_it(name))
        .collect())
}

/// Reads the backup and makes its database ready beside today's data, of which nothing is changed: but where an earlier
/// restore was stopped, that is put back first. The backup's own problems are refused here, and what the receiver will
/// have less of is said here ([`Prepared::watch`]).
///
/// `receiver` is the folder of the watch receiver's keys, for an earlier restore of 0.4.2's that had left data there.
/// The database stays settled: this program has none of 0.4.2's repairs to do on it. `lock` is the folder's
pub fn prepare<'a>(
    lock: &'a Lock,
    folder: &Folder,
    receiver: Option<&Path>,
    backup: Checked<'a>,
    how: How,
    now: Now,
) -> Result<Prepared<'a>, RestoreError> {
    begin(lock, folder, receiver, backup, how, now, false)
}

// set by a test to stand in for today's folders on a file system of their own
#[cfg(test)]
thread_local!(pub(crate) static APART: std::cell::Cell<bool> = const { std::cell::Cell::new(false) });

/// [`prepare`], also over a database of today's, nothing of which is merged
#[cfg(test)]
pub(crate) fn prepare_over<'a>(
    lock: &'a Lock,
    folder: &Folder,
    receiver: Option<&Path>,
    backup: Checked<'a>,
    now: Now,
) -> Result<Prepared<'a>, RestoreError> {
    begin(lock, folder, receiver, backup, How::KeepAccess, now, true)
}

fn begin<'a>(
    lock: &'a Lock,
    folder: &Folder,
    receiver: Option<&Path>,
    backup: Checked<'a>,
    how: How,
    now: Now,
    over_todays: bool,
) -> Result<Prepared<'a>, RestoreError> {
    let schema = backup.schema();
    if schema > VERSION.unsigned_abs() {
        return Err(Problem::Newer(schema).into());
    }
    if schema < VERSION.unsigned_abs() {
        return Err(Problem::Older(schema).into());
    }
    let (path, data) = journal::held(lock, folder)?;
    let said = journal::noted(&data);
    if matches!(said, Unfinished::Unreadable) {
        return Err(RestoreError::Unreadable);
    }
    if todays_database(&data, &said)? && !over_todays {
        return Err(RestoreError::TodaysData);
    }
    if how == How::Rollback {
        return Err(RestoreError::NothingToGoBackFrom);
    }
    let receiver = journal::receivers(receiver)?;
    let Tidied { said, stayed } = journal::tidied(&data, receiver.as_ref())?;
    let mut earlier = PutBack {
        stayed,
        ..PutBack::default()
    };
    if let Unfinished::PutBack(mut note) = said {
        if journal::aside_gone(&data, &note) {
            // nothing to put back: a backup is what is left
            journal::over(&data)?;
        } else {
            earlier.missing = journal::back(&data, &mut note, receiver.as_ref())?;
            earlier.was = true;
        }
    }
    no_journal(&data)?;
    no_own_file_system(&data)?;

    let mut made = Made {
        data: data.folder("")?,
        names: Vec::new(),
    };
    let stamp = stamp(now)?;
    let aside = new_folder(&mut made, &format!("before-restore-{stamp}"))?;
    let beside = data.folder(&aside)?;
    reached("prepare_aside");
    let read = read_through(&backup, &beside, &mut made, &stamp)?;
    reached("prepare_read");

    let ready = path.join(&aside).join(RESTORING);
    // what SQLite is asked of has to be the file that was written, before and after
    let same = || match files::leads_to(&beside, RESTORING, &ready, &read.database) {
        true => Ok(()),
        false => Err(StoreError::Io(ErrorKind::InvalidData)),
    };
    same()?;
    let asked = made_ready(&ready, &backup, folder, read.keys)?;
    reached("prepare_asked");
    same()?;
    if ["-wal", "-shm", "-journal"]
        .iter()
        .any(|suffix| beside.found(&format!("{RESTORING}{suffix}")).is_ok())
    {
        return Err(StoreError::Busy.into());
    }
    read.database.sync_all()?;
    beside.sync();
    let (handed, watch) = match read.watch {
        Some((name, held)) => {
            let slots = received(&backup, &held)?;
            held.sync_each()?;
            (Some((name, held, handed_text(&backup))), slots)
        }
        None => (None, received_none(&backup)),
    };
    data.sync();
    reached("prepare_ready");
    Ok(Prepared {
        made,
        path,
        aside,
        beside,
        database: Some(read.database),
        handed,
        watch,
        earlier,
        needs: read.needs,
        asked,
        backup,
        _lock: lock,
    })
}

/// `now` as the names of a restore's folders have it
fn stamp(now: Now) -> Result<String, StoreError> {
    let (date, [hour, minute, second]) =
        now.wall().ok_or(StoreError::Io(ErrorKind::InvalidInput))?;
    let date = date.replace('-', "");
    Ok(format!("{date}-{hour:02}{minute:02}{second:02}"))
}

/// Makes a folder that isn't there in the data folder: a second one of one second has `-1` after its name
fn new_folder(made: &mut Made, name: &str) -> Result<String, StoreError> {
    let mut name = name.to_owned();
    for _ in 0..TRIES {
        match made.data.new_folder(&name) {
            Ok(_) => {
                made.names.push(name.clone());
                return Ok(name);
            }
            Err(error) if error.kind() == ErrorKind::AlreadyExists => name.push_str("-1"),
            Err(error) => return Err(error.into()),
        }
    }
    Err(StoreError::Io(ErrorKind::AlreadyExists))
}

/// What reading the backup through gave
struct ReadThrough<'k> {
    /// The database's file, held open since it was made
    database: File,
    /// The folder the receiver's data was left in, by its name, and held
    watch: Option<(String, Held)>,
    needs: u64,
    keys: Keys<'k>,
}

/// Reads all of the backup once more, each file held to what it was when it was checked, and leaves its database in the
/// folder beside and the receiver's data in one of its own
fn read_through<'k>(
    backup: &Checked<'k>,
    beside: &Held,
    made: &mut Made,
    stamp: &str,
) -> Result<ReadThrough<'k>, RestoreError> {
    let mut database = None;
    let mut watch: Option<(String, Held)> = None;
    let mut needs = 0u64;
    let mut keys = Keys::new(backup.keys);
    let found = walk(&backup.path, &backup.limits, |name, size, from| {
        if name == MANIFEST {
            return Ok::<_, RestoreError>(());
        }
        let want = backup.digests.get(name).ok_or_else(|| changed(name))?;
        let below = name.strip_prefix(WATCH);
        let mut to = if name == DATABASE {
            Some(beside.new_file(RESTORING)?)
        } else if let Some(below) = below.and_then(|below| below.strip_prefix('/')) {
            if watch.is_none() {
                let folder = new_folder(made, &format!("{WATCH_LEFT}{stamp}"))?;
                let held = made.data.folder(&folder)?;
                watch = Some((folder, held));
            }
            match &watch {
                Some((_, held)) => Some(held.new_file(below)?),
                None => None,
            }
        } else {
            needs = needs.saturating_add(size.div_ceil(BLOCK).saturating_mul(BLOCK));
            None
        };
        let mut head = Vec::with_capacity(8);
        let read = hashed(from, |piece| {
            head.extend(piece.iter().take(8 - head.len()));
            match &mut to {
                Some(to) => to.write_all(piece).map_err(RestoreError::from),
                None => Ok(()),
            }
        })?;
        if read != *want {
            return Err(changed(name));
        }
        keys.saw_file(name, &head);
        if name == DATABASE {
            database = to;
        }
        Ok(())
    })?;
    if let Some(gone) = backup
        .digests
        .keys()
        .find(|name| !found.contains_key(*name))
    {
        return Err(changed(gone));
    }
    Ok(ReadThrough {
        database: database.ok_or(BackupError::NoDatabase)?,
        watch,
        needs,
        keys,
    })
}

/// The slots the backup says something of, each with what it was made without
fn received_none(backup: &Checked<'_>) -> BTreeMap<String, Slot> {
    let mut slots = BTreeMap::new();
    if let Some(Value::Object(said)) = backup.manifest.get("watch") {
        for slot in said.keys() {
            slots.insert(slot.as_str().to_owned(), Slot::default());
        }
    }
    for (slot, lacks) in short(&backup.manifest) {
        let trouble = None;
        slots.insert(slot, Slot { lacks, trouble });
    }
    slots
}

/// The receiver's data, left in `held`, asked: each slot's database is what the receiver makes, whole, and opens with
/// these keys, or that is said
fn received(backup: &Checked<'_>, held: &Held) -> Result<BTreeMap<String, Slot>, RestoreError> {
    let mut slots = received_none(backup);
    let mut theirs = Theirs::new(backup.limits.time, backup.limits.watch_time);
    for name in backup.digests.keys() {
        let Some((slot, database)) = watch_file(name) else {
            continue;
        };
        let of = slots.entry(slot.to_owned()).or_default();
        if !database {
            continue;
        }
        let folder = match slot {
            "" => String::new(),
            slot => format!("profiles/{slot}/"),
        };
        let below = format!("{folder}watch.db");
        let most = backup.limits.watch_db;
        let asked = receivers(held, &below, slot, backup.keys, most, &mut theirs);
        of.trouble = asked.err();
        if matches!(
            of.trouble,
            Some(
                Trouble::Wrong(Problem::WatchForeign { .. } | Problem::WatchUnreadable { .. })
                    | Trouble::Uncounted(_)
            )
        ) {
            held.folder(&folder)?.remove("watch.db")?;
            of.lacks.database = true;
        }
    }
    Ok(slots)
}

/// What the receiver takes the data by (`restore.json`)
fn handed_text(backup: &Checked<'_>) -> String {
    let mut note = Object::new();
    note.insert("backup", Value::Str(name_of(backup)));
    let created = backup.manifest.get("created").cloned();
    note.insert("created", created.unwrap_or(Value::Null));
    let profiles: BTreeSet<&str> = match backup.manifest.get("watch") {
        Some(Value::Object(said)) => said.keys().map(|slot| slot.as_str()).collect(),
        _ => BTreeSet::new(),
    };
    let profiles = profiles.into_iter().map(|slot| Value::Str(slot.to_owned()));
    note.insert("profiles", Value::Array(profiles.collect()));
    note.insert("other", Value::Array(Vec::new()));
    dumped(Value::Object(note))
}

/// The backup's own file name
fn name_of(backup: &Checked<'_>) -> String {
    let name = backup.path.file_name().unwrap_or_default();
    name.to_string_lossy().into_owned()
}

/// The backup's database at `path`, held to all that the gate holds one to and to what a check asks, and made the one to
/// be put in place: one whole file, everybody signed out. An index that lacks a row is made again
fn made_ready(
    path: &Path,
    backup: &Checked<'_>,
    folder: &Folder,
    mut keys: Keys<'_>,
) -> Result<Asked, RestoreError> {
    let db = open::of_a_backup(path, backup.limits.time).map_err(unread)?;
    let version: i64 = db
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(|error| unread(error.into()))?;
    if version > VERSION {
        return Err(Problem::Newer(version.unsigned_abs()).into());
    }
    if version != VERSION {
        return Err(Problem::WrongVersion.into());
    }
    // first: nothing that was put into the schema is run by what follows
    if let Some(found) = schema::foreign(&db, backup.limits.strict).map_err(unread)? {
        let count = found.changed.len() + found.lacking.len();
        return Err(Problem::Foreign(found.added + count as u64).into());
    }
    // the schema is Sanguity's: what the rows hold may now be as long as it is
    open::raise_length(&db)?;
    if !open::writable(&db).map_err(unread)? {
        return Err(Problem::DatabaseReadOnly.into());
    }
    open::let_write(&db).map_err(unread)?;
    let mended = !intact(&db).map_err(unread)?;
    if mended {
        let again = db.execute_batch("REINDEX").map_err(StoreError::from);
        match again.and_then(|()| intact(&db)) {
            Ok(true) => {}
            Ok(false) | Err(StoreError::Damaged | StoreError::Constraint) => {
                return Err(Problem::DatabaseDamaged.into());
            }
            Err(error) => return Err(unread(error)),
        }
    }
    let wrong = manifest::misnamed(&db, backup.keys).map_err(unread)?;
    if !wrong.is_empty() {
        return Err(Problem::Misnamed(wrong.into_iter().collect()).into());
    }
    no_start(&db, backup, folder, &mut keys)?;
    let made_again = match schema::made_again(&db) {
        Ok(made) => made,
        // rows that such an index lets there be once are there twice
        Err(StoreError::Constraint) => return Err(Problem::DatabaseDamaged.into()),
        Err(error) => return Err(unread(error)),
    };
    let have = |name: &str| backup.digests.contains_key(name);
    let missing = manifest::named_files(&db, backup.keys, folder, &have).map_err(unread)?;

    let facts = without_todays(&db, Shown::new(&name_of(backup))).map_err(unread)?;
    open::closed_whole(db).map_err(unread)?;
    Ok(Asked {
        facts,
        lacks: manifest::lacks(&missing),
        mended,
        made_again,
        needs_resealing: keys.older,
    })
}

/// What a start would refuse, or would take that isn't this install's: refused while today's data is still in its place.
/// `db` is the backup's database, whose schema has passed, and `keys` has seen its files. A check asks it too
pub(crate) fn no_start(
    db: &Connection,
    backup: &Checked<'_>,
    folder: &Folder,
    keys: &mut Keys<'_>,
) -> Result<(), RestoreError> {
    gate::ready(db).map_err(StoreError::from)?;
    if let Some(missing) = schema::missing(db).map_err(unread)? {
        return Err(StoreError::from(Refusal::Missing(missing)).into());
    }
    folders_are_its_own(db, backup)?;
    let unknown = schema::never_given(db).map_err(unread)?;
    if unknown > 0 {
        return Err(Problem::NeverGiven(unknown).into());
    }
    gate::disconnected(db).map_err(StoreError::from)?;
    gate::key(db, folder.data(), Some(backup.keys)).map_err(|refusal| match refusal {
        Refusal::OtherKey => Problem::DatabaseKey.into(),
        other => RestoreError::from(StoreError::from(other)),
    })?;
    gate::pepper_there(db).map_err(StoreError::from)?;
    saw_all(db, keys).map_err(unread)?;
    if keys.not_whole {
        return Err(Problem::OtherKey.into());
    }
    let documents = manifest::others_documents(db, backup.keys, folder).map_err(unread)?;
    if documents > 0 {
        return Err(Problem::DocumentPaths(documents).into());
    }
    Ok(())
}

/// Refused where the backup has files of profiles its database never made, as no start would take the folder
fn folders_are_its_own(db: &Connection, backup: &Checked<'_>) -> Result<(), RestoreError> {
    let given = profiles::given(db).map_err(unread)?;
    let unknown: BTreeSet<&str> = backup
        .digests
        .keys()
        .filter_map(|name| name.strip_prefix("profiles/")?.split_once('/'))
        .map(|(folder, _)| folder)
        .filter(|folder| profiles::never_made(folder, given))
        .collect();
    if unknown.is_empty() {
        return Ok(());
    }
    Err(StoreError::from(Refusal::UnknownFolders(unknown.len() as u64)).into())
}

/// Tells `keys` the key of every sealed value of the database
fn saw_all(db: &Connection, keys: &mut Keys<'_>) -> Result<(), StoreError> {
    for (table, column, _) in sealed_columns() {
        let sql = format!(
            "SELECT \"{column}\" FROM \"{table}\" NOT INDEXED WHERE \"{column}\" GLOB '{FIELD}*'"
        );
        manifest::each_row(db, &sql, |row| {
            if let [Cell::Text(stored)] = row
                && let Some(id) = key_of(stored)
            {
                keys.saw(id);
            }
        })?;
    }
    let sql = format!("SELECT k, v FROM meta NOT INDEXED WHERE v GLOB '{FIELD}*'");
    manifest::each_row(db, &sql, |row| {
        if let [Cell::Text(mark), Cell::Text(stored)] = row
            && (mark == PEPPER || MARKS.contains(&mark.as_str()))
            && let Some(id) = key_of(stored)
        {
            keys.saw(id);
        }
    })
}

/// The backup's database as it is, where there is nothing of today's to keep (`backup._ready`): everybody is signed
/// out, and this install is another one to where off-site copies are sent
fn without_todays(db: &Connection, backup: Shown) -> Result<Facts, StoreError> {
    db.execute_batch("BEGIN IMMEDIATE")?;
    let sessions = db.execute("DELETE FROM sessions", [])? as u64;
    let mut taken = [0; 2];
    for (mark, taken) in NOT_TAKEN.iter().zip(&mut taken) {
        *taken = db.execute("DELETE FROM meta WHERE k = ?1", [mark])?;
    }
    schema::raise_sessions(db)?;
    db.execute_batch("COMMIT")?;
    let [_, phrase] = taken;
    Ok(Facts {
        backup,
        kept: false,
        sessions,
        offsite_phrase: phrase > 0,
    })
}

impl From<Problem> for RestoreError {
    fn from(problem: Problem) -> Self {
        Self::Wrong(problem)
    }
}

impl<'a> Prepared<'a> {
    /// When the backup was made, as it says it
    pub fn created(&self) -> &str {
        self.backup.created()
    }

    /// By slot of the watch receiver's, what it is given: to be said before anything is replaced. Empty where the
    /// backup has nothing of the receiver's, whose data then stays as it is
    pub fn watch(&self) -> &BTreeMap<String, Slot> {
        &self.watch
    }

    /// What was put back first of an earlier restore that was stopped, and what of one couldn't be tidied away
    pub fn earlier(&self) -> &PutBack {
        &self.earlier
    }

    /// How many files the backup's database names that the backup lacks
    pub fn lacks(&self) -> Lacks {
        self.asked.lacks
    }

    /// The indexes and triggers that the backup's database hadn't, and has again
    pub fn made_again(&self) -> &[&'static str] {
        &self.asked.made_again
    }

    /// Whether an index of the backup's database lacked rows, and was made again
    pub fn indexes_mended(&self) -> bool {
        self.asked.mended
    }

    /// Puts the backup in the place of today's data. Where it fails, today's is put back and the error is why; where
    /// that fails too the error is [`RestoreError::NotPutBack`]
    pub fn swap(mut self) -> Result<Swapped<'a>, RestoreError> {
        let data = self.made.data.folder("")?;
        if data.room().is_some_and(|room| room < self.needs) {
            return Err(StoreError::Full.into());
        }
        no_own_file_system(&data)?;
        reached("restore_begun");
        let existed = todays(&data)?;
        let watch = self.handed.as_ref().map(|(name, ..)| name.as_str());
        let mut note = Journal::new(
            self.asked.facts.backup.as_str(),
            &self.aside,
            &existed,
            watch,
        );
        if let Err(error) = note.write(&data) {
            journal::over(&data)?;
            return Err(error.into());
        }
        // from here on the note says what is whose
        self.made.names.clear();
        match self.replace(&data, &mut note) {
            Ok(server) => Ok(Swapped {
                server: (!note.existed().contains(&DATABASE)).then_some(server),
                from: self,
                note,
            }),
            Err(error) => match journal::back(&data, &mut note, None) {
                Ok(missing) if missing.is_empty() => Err(error),
                Ok(missing) => Err(RestoreError::PutBackWithout(Box::new(error), missing)),
                Err(_) => Err(RestoreError::NotPutBack(Box::new(error))),
            },
        }
    }

    /// Whether the folder beside is still the one that was made, and the database in it the file that was checked
    fn as_checked(&self, data: &Held) -> Result<(), RestoreError> {
        let ready = self.path.join(&self.aside).join(RESTORING);
        let same = data.found(&self.aside)?.same(&self.beside.found(".")?)
            && self
                .database
                .as_ref()
                .is_some_and(|file| files::leads_to(&self.beside, RESTORING, &ready, file));
        if same {
            return Ok(());
        }
        Err(StoreError::Io(ErrorKind::InvalidData).into())
    }

    /// From the note to the backup's database in place. Returns the server's own files
    fn replace(
        &mut self,
        data: &Held,
        note: &mut Journal,
    ) -> Result<Vec<ServerFile>, RestoreError> {
        reached("restore_noted");
        no_journal(data)?;
        let mut existed = note.existed();
        if existed.contains(&DATABASE) {
            open::wait_for_writers(&self.path.join(DATABASE), self.options().wait)?;
            // whoever has the database open may have made its `-wal` and `-shm` meanwhile
            let now = todays(data)?;
            if now != existed {
                note.set_existed(&now);
                note.write(data)?;
                existed = now;
            }
        }
        reached("restore_locked");
        self.as_checked(data)?;
        if let Some((_, held, text)) = &self.handed {
            // what may fail of it does before anything has moved
            let mut file = held.new_file(HANDED_NEW)?;
            file.write_all(text.as_bytes())?;
            file.sync_all()?;
        }
        if existed.contains(&DATABASE) {
            move_aside(data, &self.beside, note, DATABASE)?;
            // from here on what is there by their names may be the restored database's: the note has them only where a
            // command made them until now, and they follow it
            existed = there(data)?;
            if existed.contains(&DATABASE) {
                // a command has begun one while today's is away: what lies beside it is its own, not today's
                return Err(StoreError::from(Refusal::Busy).into());
            }
            existed.insert(0, DATABASE);
            note.set_existed(&existed);
            note.write(data)?;
            existed.remove(0);
            reached("restore_looked");
        }
        for name in existed {
            // and so before every other move: one may have been begun since that look
            if data.has(DATABASE)? {
                return Err(StoreError::from(Refusal::Busy).into());
            }
            move_aside(data, &self.beside, note, name)?;
        }
        let server = self.write_files(data)?;
        for name in CONTENTS {
            if data.has(name)? {
                data.folder(name)?.sync_each()?;
            }
        }
        reached("restore_files");
        // SQLite would read one of another database into this one
        no_journal(data)?;
        for name in REPLACES.into_iter().take(3) {
            if data.has(name)? {
                return Err(StoreError::from(Refusal::Busy).into());
            }
        }
        self.as_checked(data)?;
        self.beside.rename_into(RESTORING, data, DATABASE)?;
        self.database = None;
        data.sync();
        reached("restore_in_place");
        Ok(server)
    }

    /// Writes the backup's files, each held to what it was when it was checked
    fn write_files(&self, data: &Held) -> Result<Vec<ServerFile>, RestoreError> {
        let backup = &self.backup;
        let times = match backup.manifest.get("times") {
            Some(Value::Object(times)) => Some(times),
            _ => None,
        };
        let mut server = Vec::new();
        let mut held = 0usize;
        let found = walk(&backup.path, &backup.limits, |name, size, from| {
            let top = name.split('/').next().unwrap_or_default();
            let ours = CONTENTS.contains(&top);
            if !ours && top != SERVER {
                return Ok::<_, RestoreError>(());
            }
            let want = backup.digests.get(name).ok_or_else(|| changed(name))?;
            if !ours {
                let size = usize::try_from(size).unwrap_or(usize::MAX);
                let mut bytes = Vec::new();
                // too large to be one: said as one that couldn't be put back
                let keep = held.saturating_add(size) <= MOST_SERVER;
                let read = hashed(from, |piece| {
                    if keep {
                        bytes.extend_from_slice(piece);
                    }
                    Ok::<_, RestoreError>(())
                })?;
                if read != *want {
                    return Err(changed(name));
                }
                held = held.saturating_add(bytes.len());
                server.push((name.to_owned(), keep.then_some(bytes)));
                return Ok(());
            }
            reached("restore_writing");
            let mut to = data.new_file(name)?;
            let written = hashed(from, |piece| {
                to.write_all(piece).map_err(RestoreError::from)
            })?;
            if written != *want {
                return Err(changed(name));
            }
            // the setup reads a build file whose time is another as one that was changed
            if let Some(nanos) = times.and_then(|times| whole(times.get(name))) {
                let time = UNIX_EPOCH
                    .checked_add(Duration::from_nanos(nanos))
                    .ok_or(StoreError::Io(ErrorKind::InvalidData))?;
                to.set_times(FileTimes::new().set_accessed(time).set_modified(time))?;
            }
            reached("restore_written");
            Ok(())
        })?;
        if let Some(gone) = backup
            .digests
            .keys()
            .find(|name| !found.contains_key(*name))
        {
            return Err(changed(gone));
        }
        Ok(server)
    }

    /// How the restored database is opened: a phone waits longer and has the drive itself sync
    fn options(&self) -> Options {
        // neither the time nor the version is used but in a new database
        match self.backup.limits.strict {
            Strictness::Server => Options::server(0, Version::FIRST),
            Strictness::Phone => Options::phone(0, Version::FIRST),
        }
    }
}

/// Moves a name of today's to the folder beside, and notes it. What is on another file system is copied whole, noted,
/// and only then removed, so that a stop leaves one whole copy that the note tells of
fn move_aside(
    data: &Held,
    aside: &Held,
    note: &mut Journal,
    name: &'static str,
) -> Result<(), StoreError> {
    if renamed(data, aside, name)? {
        aside.sync();
        data.sync();
        reached("restore_moved");
        note.add_moved(name);
        note.write(data)?;
        reached("restore_move_noted");
        return Ok(());
    }
    let part = unfinished_name()?;
    data.copy_into(name, aside, &part)?;
    aside.sync();
    reached("restore_copied");
    // noted first: until it has its name there, what the data folder has is all of it
    note.add_moved(name);
    note.write(data)?;
    reached("restore_copy_noted");
    aside.rename(&part, name)?;
    aside.sync();
    reached("restore_copy_named");
    data.clear(name)
}

impl Swapped<'_> {
    /// Ends the restore. `last` is the last write, in one transaction, in which the caller deletes what today's settings
    /// don't keep and writes the activity line. Then the server's own files are put where the folder has none, if it had
    /// no database, and the note goes. Where this fails the note stays: [`RestoreError::NotFinished`].
    ///
    /// The folder's lock may be let go of afterwards, and the folder opened by the gate as any other
    pub fn finish(
        self,
        last: impl FnOnce(&Write<'_>, &Facts) -> Result<(), StoreError>,
    ) -> Result<Restored, RestoreError> {
        self.finished(last)
            .map_err(|error| RestoreError::NotFinished(Box::new(error)))
    }

    fn finished(
        mut self,
        last: impl FnOnce(&Write<'_>, &Facts) -> Result<(), StoreError>,
    ) -> Result<Restored, RestoreError> {
        let Prepared {
            made,
            path,
            aside,
            beside,
            handed,
            asked,
            backup,
            ..
        } = &self.from;
        let data = &made.data;
        let options = self.from.options();
        let facts = &asked.facts;
        let hook_failed = {
            let db = open::restored(&path.join(DATABASE), &options)?;
            reached("restore_open");
            let folder = Folder::new(path);
            let saved = tx::write_alone(&db, backup.keys, &folder, |write| last(write, facts))?;
            db.close().map_err(|(_, error)| StoreError::from(error))?;
            saved.hook_failed
        };
        reached("restore_saved");
        let server = self
            .server
            .take()
            .map(|files| serve(data, beside, path, backup.keys, files));
        reached("restore_served");
        // last: a restore that was put back leaves nothing the receiver would take
        if let Some((_, held, _)) = handed {
            held.clear(HANDED)?;
            held.rename(HANDED_NEW, HANDED)?;
            held.sync();
        }
        reached("restore_handed");
        // the backup's files on disk before anything says they are
        files::everything_on_disk();
        self.note.set_done();
        self.note.write(data)?;
        reached("restore_done");
        // it is over: nothing from here on makes it one that isn't finished
        let mut untidy = Vec::new();
        if journal::over(data).is_err() {
            untidy.push(NOTE.to_owned());
        }
        reached("restore_over");
        // nothing was replaced: a folder without a file in it is no use to anybody
        let empty = beside.bare().is_ok_and(|bare| bare);
        if empty && data.clear(aside).is_err() {
            untidy.push(aside.clone());
        }
        Ok(Restored {
            facts: facts.clone(),
            aside: (!empty).then(|| aside.clone()),
            watch: handed.as_ref().map(|(name, ..)| name.clone()),
            needs_resealing: asked.needs_resealing,
            server,
            hook_failed,
            untidy,
        })
    }
}

/// Whether a name in the data folder is one that a restore, the store, the app or a phone's own restore uses there, in any letter
/// case, as some disks tell none apart: a server file is never put by it
fn taken(name: &str) -> bool {
    let top = name.split('/').next().unwrap_or_default();
    // the one letter such a disk takes for an ASCII one that `lower` leaves
    let top = pycompat::text::lower(top).replace('\u{17f}', "s");
    REPLACES.contains(&top.as_str())
        || top.starts_with(DATABASE)
        || [NOTE, NOTE_NEW, "app.lock", "ready.json"].contains(&top.as_str())
        || ["updater", "backups", "setup-code.txt", "setup-code.txt.tmp"].contains(&top.as_str())
        || journal::set_aside(&top)
        || top.starts_with(".deleting-")
}

/// A server file's name in the data folder at `data` as the settings have it, or none: outside it
/// (`backup._server_rel`)
fn server_name(said: &str, data: &Path) -> Option<String> {
    if said.is_empty() || said.contains('\\') {
        return None;
    }
    let mut plain = PathBuf::new();
    for part in data.join(said).components() {
        match part {
            Component::CurDir => {}
            Component::ParentDir => {
                plain.pop();
            }
            other => plain.push(other),
        }
    }
    Some(plain.strip_prefix(data).ok()?.to_str()?.to_owned())
}

/// The server files a backup itself writes, by their names in the data folder: the settings, and the certificate and key
/// they name (`backup._put_server_files`)
fn wanted(settings: Option<&[u8]>, data: &Path) -> BTreeSet<String> {
    let mut names = BTreeSet::from([SETTINGS.to_owned()]);
    let text = settings.and_then(|bytes| std::str::from_utf8(bytes).ok());
    let Some(Value::Object(settings)) = text.and_then(gate::parse) else {
        return names;
    };
    for part in ["good", "pending"] {
        let Some(Value::Object(values)) = settings.get(part) else {
            continue;
        };
        for name in ["HTTPS_CERT", "HTTPS_KEY"] {
            if let Some(Value::Str(said)) = values.get(name) {
                names.extend(server_name(said, data));
            }
        }
    }
    names
}

/// Puts the server's own files where the data folder has none, each whole or not at all. One that can't be is said, and
/// stops nothing
fn serve(
    data: &Held,
    beside: &Held,
    path: &Path,
    ring: &Keyring,
    files: Vec<ServerFile>,
) -> ServerFiles {
    let below = |name: &str| {
        let below = name.strip_prefix(SERVER)?.strip_prefix('/')?;
        Some(below.to_owned())
    };
    let settings = files
        .iter()
        .find(|(name, _)| below(name).as_deref() == Some(SETTINGS))
        .and_then(|(_, bytes)| bytes.as_deref());
    let wanted = wanted(settings, path);
    let mut done = ServerFiles::default();
    for (name, bytes) in &files {
        let Some(name) = below(name).filter(|name| wanted.contains(name)) else {
            continue;
        };
        if taken(&name) {
            done.failed.push(Shown::new(&name));
            continue;
        }
        let to = match put(data, beside, ring, &name, bytes.as_deref()) {
            Ok(true) => &mut done.restored,
            Ok(false) => &mut done.kept,
            Err(_) => &mut done.failed,
        };
        to.push(Shown::new(&name));
    }
    done
}

/// Puts one of them in place; false where there is one already
fn put(
    data: &Held,
    beside: &Held,
    ring: &Keyring,
    name: &str,
    bytes: Option<&[u8]>,
) -> Result<bool, StoreError> {
    if data.has(name)? {
        return Ok(false);
    }
    let bytes = bytes.ok_or(StoreError::Io(ErrorKind::FileTooLarge))?;
    let opened;
    let plain = if bytes.first_chunk::<4>().is_some_and(|head| is_sealed(head)) {
        opened = Zeroizing::new(seal::open(ring, bytes)?);
        opened.as_slice()
    } else {
        bytes
    };
    // made beside, so that a stop leaves no part of one, which would then be kept as the folder's own
    let part = unfinished_name()?;
    let mut file = beside.new_file(&part)?;
    let written = file.write_all(plain).and_then(|()| file.sync_all());
    let placed = written.and_then(|()| {
        let (folder, name) = name.rsplit_once('/').unwrap_or(("", name));
        let folder = data.folder_made(folder)?;
        beside.rename_into(&part, &folder, name)?;
        folder.sync();
        Ok(())
    });
    if placed.is_err() {
        beside.remove(&part)?;
    }
    placed?;
    Ok(true)
}

#[cfg(test)]
#[path = "../../tests/unit/restore_swap.rs"]
mod tests;
