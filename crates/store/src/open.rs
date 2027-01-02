//! The store: a data folder's database, opened, and what each connection to it is set to

use std::fmt;
use std::io::{ErrorKind, Read as _};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use rusqlite::backup::{Backup, StepResult};
use rusqlite::config::DbConfig;
use rusqlite::limits::Limit;
use rusqlite::{Connection, OpenFlags, ffi};
use vault::key::Keyring;

use crate::error::{Refusal, StoreError};
use crate::files::{self, Folder, reached};
use crate::gate::{self, Look, Passed};
use crate::lock::{self, Claim, Holder, Lock};
use crate::meta::sealed_mark;
use crate::reseal;
use crate::schema::{self, Strictness, VERSION, Version};
use crate::tx::{self, Pool, Read, Write};

/// The SQLite built into the crate
pub const SQLITE_VERSION: &str = "3.55.0";

/// What each connection keeps of its database in memory, in KiB as SQLite writes it: the file's own header may ask for
/// all of it
const CACHE: i64 = -2000;

/// Sets what the connection keeps of the database `schema` to [`CACHE`]
pub(crate) fn own_cache(db: &Connection, schema: &str) -> Result<(), StoreError> {
    db.pragma_update(Some(schema), "cache_size", CACHE)?;
    Ok(())
}

/// What every connection is set to before it is used: it waits `wait` for another's lock (at most `i32::MAX`
/// milliseconds, SQLite's longest), holds rows to their references and writes over what is deleted. An error where
/// either of the two isn't on afterwards, as inside a transaction, which leaves foreign keys as they were
pub(crate) fn every_connection(db: &Connection, wait: Duration) -> Result<(), StoreError> {
    let longest = Duration::from_millis(u64::from(i32::MAX.unsigned_abs()));
    db.busy_timeout(wait.min(longest))?;
    own_cache(db, "main")?;
    for pragma in ["foreign_keys", "secure_delete"] {
        db.pragma_update(None, pragma, true)?;
        let held: i64 = db.pragma_query_value(None, pragma, |row| row.get(0))?;
        if held != 1 {
            return Err(StoreError::Sql {
                code: ffi::SQLITE_MISUSE,
            });
        }
    }
    Ok(())
}

/// How a store's connections behave. What differs between a server and a phone is here, not in `cfg`
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Options {
    /// How long a read or a write waits for another's before it is `Busy`
    pub wait: Duration,
    /// What is saved is on the drive itself, not only in its cache (`db.whole_drive`)
    pub full_sync: bool,
    /// A phone removes nothing at a start by what the database says or lacks
    pub strict: Strictness,
    /// Connections that read, beside the one that writes: one at least
    pub readers: usize,
    /// The time a new database is marked as made at, in seconds
    pub now: i64,
    /// The version a new database says made it
    pub by: Version,
    /// The most plaintext of a file sealed whole that is sealed again, which takes about as much memory: a larger one is
    /// left. A stream of any size is sealed again in little memory
    pub whole_most: u64,
}

impl Options {
    pub fn server(now: i64, by: Version) -> Self {
        Self {
            wait: Duration::from_secs(10),
            full_sync: false,
            strict: Strictness::Server,
            readers: 4,
            now,
            by,
            // the most any file the app stores can be
            whole_most: files::MOST_UPLOAD,
        }
    }

    pub fn phone(now: i64, by: Version) -> Self {
        Self {
            wait: Duration::from_secs(30),
            full_sync: true,
            strict: Strictness::Phone,
            readers: 1,
            ..Self::server(now, by)
        }
    }
}

/// The name a new database is made under, before it is the database: nothing else has it
const NEW: &str = "sanguity.db.new";
/// What SQLite keeps beside a database
const BESIDE: [&str; 3] = ["-wal", "-shm", "-journal"];

/// A data folder's database, open.
///
/// Its fields are dropped in this order: every connection is closed before the lock is let go of, so that whoever takes
/// it next finds the database closed
pub struct Store {
    pub(crate) writer: Pool,
    pub(crate) readers: Pool,
    pub(crate) keys: Arc<Keyring>,
    pub(crate) folder: Folder,
    pub(crate) wait: Duration,
    /// Which file the database was, for a command that runs beside the app
    pub(crate) beside: Option<(u64, u64)>,
    sweep_held_back: bool,
    /// A phone's, where a missing key stops no start
    pub(crate) phone: bool,
    /// [`Options::whole_most`]
    pub(crate) whole_most: u64,
    _closed: Closed,
    _lock: Option<Lock>,
    _claim: Option<Claim>,
}

/// Lies between the connections and the lock, for a test to look as it is dropped
struct Closed;

impl Drop for Closed {
    fn drop(&mut self) {
        reached("connections_closed");
    }
}

impl fmt::Debug for Store {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Store")
    }
}

impl Store {
    /// Opens the folder that passed the gate and keeps its lock until the store is dropped. Under it: what stopped
    /// writes left is removed, everything is made the app's own user's alone, a new database is made or the one there
    /// is opened, and what stopped deletions of profiles left is swept.
    ///
    /// Refused as `OtherKey`, with nothing written, where [`crate::gate::enter`] was given other keys than these.
    ///
    /// `Refused(Busy)` from the gate and `Busy` from here are the caller's to try again. A restore's note that says it
    /// is done stays as it is.
    ///
    /// The key has to be on the disk before a new database is made: with another key afterwards the folder is refused
    pub fn open(passed: Passed, keys: Keyring, options: Options) -> Result<Store, StoreError> {
        // before anything is written: the gate tried the data with its keys, and these are to be the same
        if !passed.tried(&keys) {
            return Err(Refusal::OtherKey.into());
        }
        // a phone's data was not asked whether 0.4.2 has finished with it, which a server's has to be
        if *passed.found() == Look::Phone && options.strict != Strictness::Phone {
            return Err(Refusal::NotSettled.into());
        }
        // first, so that it is dropped last, on every way out
        let (lock, data, found) = passed.into_parts();
        let folder = Folder::new(&data);
        files::clear_temporaries(&folder);
        files::keep_private(&folder);
        let store = (|| {
            if found == Look::New {
                make_database(&data, &keys, &options)?;
            } else {
                remove_new(&data)?;
            }
            let mut store = Self::connected(folder, keys, &options, None, |db| {
                set_up_first(db)?;
                // read whole once, by the first start that finds them and drops them: this connection holds them until
                // it is closed
                schema::drop_statistics(db)
            })?;
            // on a phone the database may lack a profile it had, and nothing yet says whether it does: none is removed
            store.sweep_held_back = store.sweep(options.strict == Strictness::Server)?;
            Ok(store)
        })();
        match store {
            Ok(store) => Ok(Store {
                _lock: Some(lock),
                ..store
            }),
            Err(error) => Err(at_start(error)),
        }
    }

    /// The store for a command that runs beside the app, only while the Rust app has the folder: it holds no lock,
    /// does none of what a start does, and each write is refused once the app has stopped. `Refused(Busy)` where
    /// nobody has the folder or the app is still starting: try again, the gate first.
    ///
    /// [`crate::gate::look`] and [`crate::gate::enter`] refuse the folder to this process while it has the store.
    ///
    /// Only writes ask who has the folder: reads and copies go on from the database that was opened, whatever has
    /// become of the folder since. And while the store lives a start of the app may find the database in use, so a
    /// command drops it as soon as its work is done. [`crate::gate::enter`] answers `Busy` for as long as that lasts, so
    /// whoever starts the app tries again until the command is done
    pub fn beside(folder: &Path, keys: Keyring, options: Options) -> Result<Store, StoreError> {
        let data = std::fs::canonicalize(folder).map_err(|_| Refusal::CannotWrite)?;
        // refused where this process has the folder already: its own store is what to use
        let claim = lock::claim(&data)?;
        app_has(lock::holder(&data)?)?;
        gate::note(&data)?;
        let database = data.join(DATABASE);
        let which = which(&database).ok_or(Refusal::Busy)?;
        let store = Self::connected(Folder::new(&data), keys, &options, Some(which), |db| {
            let mode: String = db.pragma_query_value(None, "journal_mode", |row| row.get(0))?;
            let version: i64 = db.pragma_query_value(None, "user_version", |row| row.get(0))?;
            if version > VERSION {
                return Err(Refusal::Newer(version).into());
            }
            if version < VERSION {
                return Err(Refusal::Older(version).into());
            }
            gate::ready(db)?;
            if mode != "wal" {
                return Err(Refusal::Busy.into());
            }
            Ok(())
        })
        .map_err(at_start)?;
        {
            // so that nothing is sealed with a key the data isn't sealed with
            let db = store.readers.take(store.wait)?;
            gate::key(&db.db, &data, Some(&store.keys))?;
        }
        Ok(Store {
            _claim: Some(claim),
            ..store
        })
    }

    /// The connections to the database that is there, none of which makes one. `first` is done on the writer before
    /// the others are made
    fn connected(
        folder: Folder,
        keys: Keyring,
        options: &Options,
        beside: Option<(u64, u64)>,
        first: impl FnOnce(&Connection) -> Result<(), StoreError>,
    ) -> Result<Store, StoreError> {
        let path = folder.data().join(DATABASE);
        let writer = connect(&path, options)?;
        first(&writer)?;
        let readers = (0..options.readers.max(1))
            .map(|_| {
                let db = connect(&path, options)?;
                db.pragma_update(None, "query_only", true)?;
                Ok(db)
            })
            .collect::<Result<Vec<_>, StoreError>>()?;
        Ok(Store {
            writer: Pool::new(vec![writer]),
            readers: Pool::new(readers),
            keys: Arc::new(keys),
            folder,
            wait: options.wait,
            beside,
            sweep_held_back: false,
            phone: options.strict == Strictness::Phone,
            whole_most: options.whole_most,
            _closed: Closed,
            _lock: None,
            _claim: None,
        })
    }

    /// The keys the data is sealed with, for what reads a profile's rows and files
    /// (`records::snapshot`) and what writes a sealed file
    pub fn keys(&self) -> &Keyring {
        &self.keys
    }

    /// [`Store::keys`], for what outlives the borrow of the store
    pub fn shared_keys(&self) -> Arc<Keyring> {
        Arc::clone(&self.keys)
    }

    /// The data folder the store has open
    pub fn folder(&self) -> &Folder {
        &self.folder
    }

    /// Whether the start removed no folder of a deleted profile because the table of profiles is not whole, for the
    /// person to be told: the database is damaged. Always false beside the app and on a phone, which removes none
    #[must_use]
    pub fn sweep_held_back(&self) -> bool {
        self.sweep_held_back
    }

    /// A temporary copy of the database as it is now, its values sealed as they are: SQLite's own, in memory up to
    /// [`COPY_KEPT`] and past that in a file without a name. No writer waits for it
    pub fn copied(&self) -> Result<Copy, StoreError> {
        let from = self.readers.take(self.wait)?;
        let mut db = Connection::open("")?;
        every_connection(&db, self.wait)?;
        // its own, in place of every connection's
        db.pragma_update(None, "cache_size", -(COPY_KEPT >> 10))?;
        #[cfg(test)]
        if let Some(pages) = COPY_PAGES.get() {
            db.pragma_update(None, "max_page_count", pages)?;
        }
        all_at_once(&from.db, &mut db)?;
        db.pragma_update(None, "query_only", true)?;
        Ok(Copy {
            db,
            keys: Arc::clone(&self.keys),
            phone: self.phone,
        })
    }
}

impl Store {
    /// A copy of the database as it is now into the empty file at `to`, a full path with no link in it, which the
    /// caller has made: [`Store::copied`]'s, made where it can be archived. Nothing is made or removed by its path,
    /// and its journal is kept in memory. No writer waits for it; where there is one reader, as on a phone, reads do
    /// until it is made. Returns the bytes the copy has
    pub(crate) fn copy_to(&self, to: &Path) -> Result<u64, StoreError> {
        let from = self.readers.take(self.wait)?;
        let page: i64 = from
            .db
            .pragma_query_value(None, "page_size", |row| row.get(0))?;
        let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let mut db = Connection::open_with_flags(to, flags)?;
        own_cache(&db, "main")?;
        db.pragma_update(None, "journal_mode", "MEMORY")?;
        let pages = all_at_once(&from.db, &mut db)?;
        db.close().map_err(|(_, error)| StoreError::from(error))?;
        let size = i64::from(pages).saturating_mul(page);
        Ok(u64::try_from(size).unwrap_or_default())
    }
}

/// Copies all of one database into another in one step, which is one moment of it. Returns the pages it has
fn all_at_once(from: &Connection, to: &mut Connection) -> Result<i32, StoreError> {
    let backup = Backup::new(from, to)?;
    match backup.step(-1)? {
        StepResult::Done => Ok(backup.progress().pagecount),
        _ => Err(StoreError::Busy),
    }
}

/// [`in_memory_within`], with the time one of its length is given, of `time`
#[cfg(test)]
pub(crate) fn in_memory(bytes: &[u8], time: Duration) -> Result<Connection, StoreError> {
    in_memory_within(bytes, allowed(time, bytes.len() as u64))
}

/// A database read from `bytes`, which are all of it, in memory alone and to be read only: a watch receiver's, which
/// it writes from memory too. Nothing in its schema is trusted, which is read under [`SCHEMA_VALUE`], [`SCHEMA_STEPS`]
/// and [`SCHEMA_COLUMNS`], and a table of statistics has to be as SQLite writes it. All that is asked of it is within
/// `time`, as [`within`] counts it, and nothing longer or wider is read until [`raise_length`]
fn in_memory_within(bytes: &[u8], time: Duration) -> Result<Connection, StoreError> {
    let mut db = Connection::open_in_memory()?;
    schema_limits(&db, SCHEMA_VALUE)?;
    db.deserialize_read_exact("main", bytes, bytes.len(), true)?;
    db.pragma_update(None, "trusted_schema", false)?;
    // before any statement that reads the schema
    let late = schema_within(&mut db, time)?;
    let plain = schema::plain_statistics(&db);
    // SQLite passes over a stop that comes while it loads the statistics
    if late() {
        return Err(StoreError::TookTooLong);
    }
    if !plain? {
        return Err(StoreError::Damaged);
    }
    own_cache(&db, "main")?;
    Ok(db)
}

/// The time all the receivers' databases of one backup are asked in, together
pub(crate) struct Theirs {
    /// What one of up to 64 MiB is given of it
    pub(crate) time: Duration,
    /// What is left of the time of all of them
    pub(crate) left: Duration,
}

impl Theirs {
    pub(crate) fn new(time: Duration, left: Duration) -> Self {
        Self { time, left }
    }

    /// Asks `ask` of the database `bytes` are, in what one of their length is given and no more than is left, and
    /// counts what that took against it
    pub(crate) fn ask<T>(
        &mut self,
        bytes: Vec<u8>,
        ask: impl FnOnce(&Connection) -> Result<T, StoreError>,
    ) -> Result<T, StoreError> {
        let given = allowed(self.time, bytes.len() as u64).min(self.left);
        if self.left.is_zero() {
            return Err(StoreError::TookTooLong);
        }
        let from = Instant::now();
        let asked = in_memory_within(&bytes, given).and_then(|db| {
            // the database is SQLite's own copy
            drop(bytes);
            ask(&db)
        });
        reached("receiver");
        self.left = self.left.saturating_sub(from.elapsed());
        asked
    }
}

/// Instructions of SQLite's between two looks at the clock
const STEPS: i32 = 1000;

/// The time a database of `bytes` is given, of `time` for each 64 MiB begun
pub(crate) fn allowed(time: Duration, bytes: u64) -> Duration {
    let parts = u32::try_from(1 + (bytes >> 26)).unwrap_or(u32::MAX);
    time.saturating_mul(parts)
}

/// From now on, stops every statement of `db` once `time` has passed: it is then `TookTooLong`. Returns what says
/// whether it has
pub(crate) fn within(
    db: &mut Connection,
    time: Duration,
) -> Result<impl Fn() -> bool + use<>, StoreError> {
    let from = Instant::now();
    let late = move || from.elapsed() >= time;
    db.progress_handler(STEPS, Some(late))?;
    Ok(late)
}

/// The longest of anything while a backup's database has its schema read and compared. Sanguity's longest statement is
/// just under three quarters of it
pub(crate) const SCHEMA_VALUE: i32 = 1536;

/// The most of SQLite's steps that a backup's database is given to have its schema read: our own takes under a third of
/// them. Statistics are loaded after it, as far as what is left goes
pub(crate) const SCHEMA_STEPS: u32 = 3700;

/// The most columns of a table or a result while a backup's database has its schema read and compared: our widest table
/// has under half of them
pub(crate) const SCHEMA_COLUMNS: i32 = 60;

/// The columns SQLite takes as it is built
const MOST_COLUMNS: i32 = 2000;

/// Holds a database that isn't ours to what its schema may take, before it is read
fn schema_limits(db: &Connection, longest: i32) -> Result<(), StoreError> {
    db.set_limit(Limit::SQLITE_LIMIT_LENGTH, longest)?;
    db.set_limit(Limit::SQLITE_LIMIT_COLUMN, SCHEMA_COLUMNS)?;
    Ok(())
}

/// Has SQLite read the schema of `db` in at most [`SCHEMA_STEPS`], and leaves it under `time` alone, returning what says
/// whether that has passed, as [`within`] does. A schema that takes more is no Sanguity database's: `Damaged`
fn schema_within(
    db: &mut Connection,
    time: Duration,
) -> Result<impl Fn() -> bool + use<>, StoreError> {
    let from = Instant::now();
    let over = Arc::new(AtomicBool::new(false));
    let seen = Arc::clone(&over);
    let mut steps = 0;
    db.progress_handler(
        1,
        Some(move || {
            steps += 1;
            if steps > SCHEMA_STEPS {
                seen.store(true, Ordering::Relaxed);
            }
            steps > SCHEMA_STEPS || from.elapsed() >= time
        }),
    )?;
    // preparing reads the schema; nothing is run
    let read = db.prepare("SELECT 1 FROM sqlite_master").map(drop);
    // one that stops in the statistics, which SQLite loads last, is passed over by SQLite: the schema is read by then,
    // and what was held of them is no more than the steps let through. Any other error is met again by the next statement
    if read.is_err() && over.load(Ordering::Relaxed) {
        return Err(StoreError::Damaged);
    }
    within(db, time.saturating_sub(from.elapsed()))
}

/// The longest text or blob read from a database that came in a backup
const LONGEST_VALUE: i32 = 256 << 20;

/// Lets a database that came in a backup be read at its full length and width, once its schema is known
pub(crate) fn raise_length(db: &Connection) -> Result<(), StoreError> {
    db.set_limit(Limit::SQLITE_LIMIT_LENGTH, LONGEST_VALUE)?;
    db.set_limit(Limit::SQLITE_LIMIT_COLUMN, MOST_COLUMNS)?;
    Ok(())
}

/// The database of a backup, unpacked at `path`, a full path with no link in it, to be read only, under
/// [`SCHEMA_VALUE`] and [`SCHEMA_COLUMNS`] until [`raise_length`], within `time` as [`within`] counts it. Nothing in its schema
/// is trusted: whoever made it may have put anything there. The file is a copy of the caller's own, opened for writing
/// though nothing is written: on a read-only file SQLite's `integrity_check` doesn't ask a table's `CHECK` rules
pub(crate) fn of_a_backup(path: &Path, time: Duration) -> Result<Connection, StoreError> {
    let bytes = std::fs::metadata(path)?.len();
    // by the first page, before the schema: in UTF-16 our own statements are longer than is read
    if utf16(path)? {
        return Err(StoreError::Encoding);
    }
    let db = quiet_under(path, true, Some((SCHEMA_VALUE, time, bytes)))?;
    let encoding: String = db.pragma_query_value(None, "encoding", |row| row.get(0))?;
    if encoding != "UTF-8" {
        return Err(StoreError::Encoding);
    }
    Ok(db)
}

/// Whether SQLite would write to the database, by what its first page says. Writes nothing, and may be asked while `db`
/// is set to only read; one opened from a read-only file, or as one, is never writable
pub(crate) fn writable(db: &Connection) -> Result<bool, StoreError> {
    // known once a page is read
    db.query_row("SELECT COUNT(*) FROM sqlite_master", [], |_| Ok(()))?;
    Ok(!db.is_readonly("main")?)
}

/// Lets a backup's database that has passed be written to. It keeps no journal, neither by its
/// path nor in memory, where it would be as large as what is changed: a write that fails leaves the copy to be thrown away
pub(crate) fn let_write(db: &Connection) -> Result<(), StoreError> {
    db.pragma_update(None, "query_only", false)?;
    let mode: String = db.query_row("PRAGMA journal_mode=OFF", [], |row| row.get(0))?;
    if mode != "off" {
        return Err(StoreError::Busy);
    }
    schema::drop_statistics(db)
}

/// Closes a backup's database that was written to, as one file in the mode the app keeps it in: opened where it is put,
/// it then makes no journal that a stop would leave for the database that was there before
pub(crate) fn closed_whole(db: Connection) -> Result<(), StoreError> {
    let mode: String = db.query_row("PRAGMA journal_mode=WAL", [], |row| row.get(0))?;
    if mode != "wal" {
        return Err(StoreError::Busy);
    }
    db.set_db_config(DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, false)?;
    db.close().map_err(|(_, error)| StoreError::from(error))
}

/// The one connection to a database a restore has put at `path`, a full path with no link in it
pub(crate) fn restored(path: &Path, options: &Options) -> Result<Connection, StoreError> {
    let db = connect(path, options)?;
    set_up_first(&db)?;
    Ok(db)
}

/// Waits until nobody is writing to the database at `path`, a full path with no link in it, that a restore is to move:
/// a command beside the app then sees the restore's note before it writes again. The database and its `-wal` stay as
/// they are. `Busy` where another writes for longer than `wait`. One that SQLite can't read has nobody writing to it
pub(crate) fn wait_for_writers(path: &Path, wait: Duration) -> Result<(), StoreError> {
    let mut wal = path.as_os_str().to_owned();
    wal.push("-wal");
    let has_wal = std::fs::symlink_metadata(&wal).is_ok();
    let took = |alone: bool| -> Result<(), StoreError> {
        let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        // it reads nothing but the first page, so holds nothing by the file's own cache size: that is not set here, as
        // setting it reads the schema
        let db = Connection::open_with_flags(path, flags)?;
        // a `-wal` that was there is left as it is; one made here is empty, and goes
        db.set_db_config(
            DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE,
            has_wal || !alone,
        )?;
        if alone {
            // the index of the `-wal` is then kept in memory, and `-shm` neither read nor made
            db.busy_timeout(Duration::ZERO)?;
            db.pragma_update(None, "locking_mode", "EXCLUSIVE")?;
        } else {
            db.busy_timeout(wait)?;
        }
        db.execute_batch("BEGIN IMMEDIATE; ROLLBACK")?;
        Ok(())
    };
    let took = match took(true) {
        // another has it open, and so its `-wal` and `-shm` are there
        Err(StoreError::Busy) => took(false),
        took => took,
    };
    match took {
        Err(StoreError::Busy) => Err(StoreError::Busy),
        _ => Ok(()),
    }
}

/// The database that may be in use, at `path`, a full path with no link in it, to read it as any other reader does
pub(crate) fn reading(path: &Path) -> Result<Connection, StoreError> {
    let flags = OpenFlags::SQLITE_OPEN_READ_ONLY
        | OpenFlags::SQLITE_OPEN_NOFOLLOW
        | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let db = Connection::open_with_flags(path, flags)?;
    db.busy_timeout(LOOK_WAIT)?;
    own_cache(&db, "main")?;
    Ok(db)
}

/// Pages copied between two looks at the time
const PAGES: i32 = 1024;

/// All of `db` into the empty file at `to`, as one file
pub(crate) fn copied(db: &Connection, to: &Path, time: Duration) -> Result<(), StoreError> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
        | OpenFlags::SQLITE_OPEN_NOFOLLOW
        | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let mut into = Connection::open_with_flags(to, flags)?;
    own_cache(&into, "main")?;
    into.pragma_update(None, "journal_mode", "MEMORY")?;
    {
        let backup = Backup::new(db, &mut into)?;
        let began = Instant::now();
        loop {
            match backup.step(PAGES)? {
                StepResult::Done => break,
                StepResult::More => {}
                _ => return Err(StoreError::Busy),
            }
            if began.elapsed() >= time {
                return Err(StoreError::TookTooLong);
            }
        }
    }
    // a copy of a database in WAL mode says it is one, and would be given a `-wal` as it is opened
    let mode: String = into.query_row("PRAGMA journal_mode=DELETE", [], |row| row.get(0))?;
    if mode != "delete" {
        return Err(StoreError::Busy);
    }
    into.close().map_err(|(_, error)| StoreError::from(error))
}

/// Whether the database in the file at `path`, which nobody has open, says in its header that its text is UTF-16
pub(crate) fn utf16(path: &Path) -> Result<bool, StoreError> {
    let mut header = [0; 60];
    let mut file = std::fs::File::open(path)?;
    if file.read_exact(&mut header).is_err() {
        return Ok(false);
    }
    Ok(header.starts_with(b"SQLite format 3\0")
        && matches!(header.last_chunk(), Some([0, 0, 0, 2 | 3])))
}

/// The database at `from`, a full path with no link in it, copied into the empty file at `to`: read by SQLite alone, as
/// the gate reads one, so that nothing of it or beside it is changed. Where another has it open it is read as any reader
/// does. All rows that are saved are in the copy, which is one file
pub(crate) fn copied_whole(
    from: &Path,
    wal_waits: bool,
    to: &Path,
    time: Duration,
) -> Result<(), StoreError> {
    let copy = |db: Connection| copied(&db, to, time);
    match quiet(from, wal_waits).and_then(&copy) {
        Err(StoreError::Busy) => copy(reading(from)?),
        copied => copied,
    }
}

/// Bytes of a copy that stay in memory
const COPY_KEPT: i64 = 16 << 20;

/// A connection to the database at `path`, a full path with no link in it, which has to be there
fn connect(path: &Path, options: &Options) -> Result<Connection, StoreError> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
        | OpenFlags::SQLITE_OPEN_NOFOLLOW
        | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let db = Connection::open_with_flags(path, flags)?;
    // SQLite opens what it can't write to for reading alone, and says nothing: asked before anything is read, which
    // would make a `-shm` that nothing can open again
    if db.is_readonly("main")? {
        return Err(StoreError::ReadOnly);
    }
    set(&db, options)?;
    Ok(db)
}

/// [`every_connection`], and what else the options ask
fn set(db: &Connection, options: &Options) -> Result<(), StoreError> {
    every_connection(db, options.wait)?;
    // what is committed is on the disk
    db.pragma_update(None, "synchronous", "FULL")?;
    if options.full_sync {
        db.pragma_update(None, "fullfsync", true)?;
        db.pragma_update(None, "checkpoint_fullfsync", true)?;
    }
    Ok(())
}

/// Puts the database in WAL, as 0.4.2 keeps it, where it is not
fn set_up_first(db: &Connection) -> Result<(), StoreError> {
    let mode: String = db.query_row("PRAGMA journal_mode=WAL", [], |row| row.get(0))?;
    if mode == "wal" {
        Ok(())
    } else {
        Err(StoreError::Busy)
    }
}

/// What a failure at a start is: one for want of permission says the folder can't be written to
fn at_start(error: StoreError) -> StoreError {
    let denied = match &error {
        StoreError::ReadOnly => true,
        StoreError::Io(kind) => matches!(
            kind,
            ErrorKind::PermissionDenied | ErrorKind::ReadOnlyFilesystem
        ),
        // SQLITE_PERM and SQLITE_CANTOPEN, whatever their extended codes
        StoreError::Sql { code } => matches!(code & 0xff, 3 | 14),
        _ => false,
    };
    if denied {
        Refusal::CannotWrite.into()
    } else {
        error
    }
}

/// Refused but where the Rust app has the folder
pub(crate) fn app_has(holder: Holder) -> Result<(), Refusal> {
    match holder {
        Holder::Rust => Ok(()),
        Holder::Python => Err(Refusal::PythonRunning),
        Holder::Nobody => Err(Refusal::Busy),
    }
}

/// Which file is at `path`, a link there not followed, and the file never opened; none where there is none
pub(crate) fn which(path: &Path) -> Option<(u64, u64)> {
    let found = std::fs::symlink_metadata(path).ok()?;
    Some((found.dev(), found.ino()))
}

/// Removes what a stop while a new database was made left, under the folder's lock
fn remove_new(data: &Path) -> Result<(), StoreError> {
    files::remove(&data.join(NEW))?;
    for suffix in BESIDE {
        files::remove(&data.join(format!("{NEW}{suffix}")))?;
    }
    Ok(())
}

/// Makes a new install's database, with its pepper, under another name, has all of it on disk in the one file, and only then gives it
/// the database's name: a stop at any step leaves a folder the next start takes as new, or one that is made
fn make_database(data: &Path, keys: &Keyring, options: &Options) -> Result<(), StoreError> {
    remove_new(data)?;
    let new = data.join(NEW);
    drop(files::new_private(&new)?);
    reached("new_file");
    let db = connect(&new, options)?;
    set_up_first(&db)?;
    schema::create(&db, options.now, &options.by)?;
    reached("new_schema");
    // with its pepper, before it has the database's name: no database of ours is without one
    let pepper = sealed_mark(keys, &reseal::new_pepper()?)?;
    db.execute(
        "INSERT INTO meta(k, v) VALUES(?1, ?2)",
        [reseal::PEPPER, &pepper],
    )?;
    let busy: i64 = db.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |row| row.get(0))?;
    db.close().map_err(|(_, error)| StoreError::from(error))?;
    // nothing may be left in a `-wal`, which would not go with the file
    let wal = data.join(format!("{NEW}-wal"));
    if busy != 0 || std::fs::symlink_metadata(&wal).is_ok_and(|found| found.len() > 0) {
        return Err(StoreError::Busy);
    }
    reached("new_closed");
    files::sync(&new)?;
    reached("new_synced");
    let database = data.join(DATABASE);
    // a second name is never given over a file, as a rename is: a command of 0.4.2 takes no lock
    match files::hard_link(&new, &database) {
        Ok(()) => {
            reached("new_linked");
            files::unlink(&new)?;
        }
        Err(error) if error.kind() == ErrorKind::AlreadyExists => return Err(StoreError::Busy),
        // a file system without hard links, as a phone's
        Err(_) if which(&database).is_none() => files::rename(&new, &database)?,
        Err(_) => return Err(StoreError::Busy),
    }
    reached("new_named");
    files::sync_folder_of(&database);
    Ok(())
}

#[cfg(test)]
thread_local! {
    /// The most pages a copy may have while a test has this thread, for a disk with no more room
    static COPY_PAGES: std::cell::Cell<Option<i64>> = const { std::cell::Cell::new(None) };
}

/// A temporary copy of the database, which goes as it is dropped
pub struct Copy {
    db: Connection,
    keys: Arc<Keyring>,
    phone: bool,
}

impl fmt::Debug for Copy {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Copy")
    }
}

impl Copy {
    /// Runs `f` on the copy
    pub fn read<T, E: From<StoreError>>(
        &self,
        f: impl FnOnce(&Read<'_>) -> Result<T, E>,
    ) -> Result<T, E> {
        f(&Read {
            db: &self.db,
            keys: &self.keys,
            phone: self.phone,
        })
    }

    /// Tries a write on the copy: `may` is asked and `f` run as by [`Store::write`], in one transaction that `f` can
    /// read what it wrote in, and that is then thrown away: the copy stays as it was made. Nothing reaches the data
    /// folder: a profile's folder isn't moved, and what [`Write::after_commit`] and [`Write::remove_after`] are given
    /// never runs. `Full` where there is no room for what is written.
    ///
    /// Two things reach past the copy: a [`Store::write`] that `f` itself calls is the store's own, and a number from
    /// [`crate::rows::install::upload_numbers::number_ahead`] is not kept for anyone, so no file may be written under it
    pub fn write<T, E: From<StoreError>>(
        &mut self,
        may: impl FnOnce(&Read<'_>) -> Result<(), E>,
        f: impl FnOnce(&Write<'_>) -> Result<T, E>,
    ) -> Result<T, E> {
        let writable = self.db.pragma_update(None, "query_only", false);
        writable.map_err(StoreError::from)?;
        let _again = ReadOnlyAgain(&self.db);
        let read = Read {
            db: &self.db,
            keys: &self.keys,
            phone: self.phone,
        };
        tx::thrown_away(read, may, f)
    }
}

/// A copy's connection set to only read again as this is dropped, on every way out
struct ReadOnlyAgain<'a>(&'a Connection);

impl Drop for ReadOnlyAgain<'_> {
    fn drop(&mut self) {
        let again = self.0.pragma_update(None, "query_only", true);
        again.ok(); // weakened: a copy hands out nothing that writes but through `write`
    }
}

/// The database's name in the data folder
pub(crate) const DATABASE: &str = "sanguity.db";

/// How long the quiet open waits for another's lock on the database: under the folder's lock nobody holds one for long
const LOOK_WAIT: Duration = Duration::from_secs(1);

/// Opens the database at `path`, a full path with no link in it, to read it with nothing in the folder changed. Where
/// rows wait in its `-wal` (`wal_waits`): as the only one that has it, so that the index of the `-wal` is kept in
/// memory and `-shm` is neither read nor made, and with no checkpoint as it closes. Where none do: as a file nobody
/// changes, which makes no `-wal`. Nothing holds others to that: a command of 0.4.2 (`server.manage`) opens the
/// database without asking for `app.lock`, so the caller sees afterwards that the files are as they were. Neither may
/// be used on a database with a journal to play back
pub(crate) fn quiet(path: &Path, wal_waits: bool) -> Result<Connection, StoreError> {
    quiet_under(path, wal_waits, None)
}

/// [`quiet`], for one that isn't ours with nothing longer than `most` read and all of it within a time, from before the
/// first statement
fn quiet_under(
    path: &Path,
    wal_waits: bool,
    theirs: Option<(i32, Duration, u64)>,
) -> Result<Connection, StoreError> {
    let flags = OpenFlags::SQLITE_OPEN_NO_MUTEX | OpenFlags::SQLITE_OPEN_NOFOLLOW;
    let mut db = if wal_waits {
        let db = Connection::open_with_flags(path, flags | OpenFlags::SQLITE_OPEN_READ_WRITE)?;
        db.set_db_config(DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, true)?;
        db
    } else {
        let flags = flags | OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_URI;
        Connection::open_with_flags(as_it_is(path), flags)?
    };
    if let Some((most, time, bytes)) = theirs {
        let _late = within(&mut db, allowed(time, bytes))?;
        schema_limits(&db, most)?;
    }
    if wal_waits {
        db.pragma_update(None, "locking_mode", "EXCLUSIVE")?;
    }
    if let Some((_, time, bytes)) = theirs {
        db.pragma_update(None, "trusted_schema", false)?;
        db.pragma_update(None, "cell_size_check", true)?;
        // before any statement that reads the schema, as setting the cache's size does
        let _late = schema_within(&mut db, allowed(time, bytes))?;
    }
    every_connection(&db, LOOK_WAIT)?;
    db.pragma_update(None, "query_only", true)?;
    Ok(db)
}

/// `path` as an SQLite URI that says the file is not changed by anyone
fn as_it_is(path: &Path) -> String {
    let mut uri = String::from("file:");
    for &byte in path.as_os_str().as_bytes() {
        if byte.is_ascii_alphanumeric() || b"/-._~".contains(&byte) {
            uri.push(char::from(byte));
        } else {
            uri.push_str(&format!("%{byte:02X}"));
        }
    }
    uri.push_str("?mode=ro&immutable=1");
    uri
}

#[cfg(test)]
#[path = "../tests/unit/quiet_open.rs"]
mod tests;

#[cfg(test)]
#[path = "../tests/unit/every_connection.rs"]
mod every;

#[cfg(test)]
#[path = "../tests/unit/store_open.rs"]
mod store;

#[cfg(test)]
#[path = "../tests/unit/copy_room.rs"]
mod copy_room;
