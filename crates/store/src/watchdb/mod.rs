//! The phone receiver's database: held in memory and saved as one sealed file, `watch.db`, as `watch/receiver.py` keeps
//! it. No plain byte of it is written anywhere: SQLite has no file here, and keeps its journal and what it sorts in
//! memory.
//!
//! Each slot has one: the receiver's own folder is slot `""`, and `profiles/<number>` in it is any other's.

use std::cell::Cell;
use std::ffi::OsStr;
use std::fmt;
use std::fs::File;
use std::io::{ErrorKind, Read as _};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use flate2::read::MultiGzDecoder;
use pycompat::date::{Date, DateTime, Offset};
use rusqlite::{Connection, OptionalExtension, ffi};
use sha2::{Digest, Sha256};
use vault::error::VaultError;
use vault::key::{KeyId, Keyring};
use vault::seal;
use vault::stream::{self, Opener};

use crate::backup::create::walk;
use crate::backup::manifest::hex;
use crate::backup::names::is_slot;
use crate::error::{Refusal, StoreError};
use crate::files::{self, Entry, Folder, Held};
use crate::open;
use tables::{Said, Slot};
use take::Changed;

pub mod marks;
pub mod read;
pub mod tables;
pub mod take;

/// Its name in a slot's folder
const NAME: &str = "watch.db";
/// The folder of a slot's archived uploads
const RAW: &str = "raw";

/// The day 1970-01-01 is, as Python counts days
const EPOCH: i64 = 719_163;
const DAY: i64 = 86_400_000_000;

/// A moment: microseconds since 1970, UTC
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Moment(pub i64);

impl Moment {
    /// An error in a year that no date has
    fn utc(self) -> Result<DateTime, StoreError> {
        let date = Date::from_ordinal(EPOCH + self.0.div_euclid(DAY));
        let within = self.0.rem_euclid(DAY);
        let second = within / 1_000_000;
        let part = |n: i64| u8::try_from(n).unwrap_or_default();
        Ok(DateTime {
            date: date.ok_or(StoreError::Io(ErrorKind::InvalidInput))?,
            hour: part(second / 3600),
            minute: part(second / 60 % 60),
            second: part(second % 60),
            micro: u32::try_from(within % 1_000_000).unwrap_or_default(),
            offset: Some(Offset(0, 0)),
        })
    }

    /// As the receiver marks a save and names an upload's file: `%Y%m%d%H%M%S%f`
    fn stamp(self) -> Result<String, StoreError> {
        let at = self.utc()?;
        let date = at.date.isoformat().replace('-', "");
        let (hour, minute, second) = (at.hour, at.minute, at.second);
        Ok(format!(
            "{date}{hour:02}{minute:02}{second:02}{:06}",
            at.micro
        ))
    }

    /// The moment a stamp says, as an [`Archived`] upload has one; none for any other text
    pub fn of_stamp(stamp: &str) -> Option<Moment> {
        if stamp.len() != 20 || !stamp.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let part = |from: usize, to: usize| stamp.get(from..to);
        let (year, month, day) = (part(0, 4)?, part(4, 6)?, part(6, 8)?);
        let date = Date::parse(&format!("{year}-{month}-{day}"))?;
        let number = |from, to| part(from, to)?.parse::<i64>().ok(); // weakened: digits alone, and none gives none
        let (hour, minute, second) = (number(8, 10)?, number(10, 12)?, number(12, 14)?);
        if hour > 23 || minute > 59 || second > 59 {
            return None;
        }
        let seconds = (hour * 60 + minute) * 60 + second;
        let days = date.ordinal() - EPOCH;
        Some(Moment(days * DAY + seconds * 1_000_000 + number(14, 20)?))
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
            opened: u64::from(i32::MAX.unsigned_abs()),
            held: 1 << 30,
            upload: 64 << 20,
        }
    }
}

/// The most of an archived upload's file that is read, as a backup takes it: 32 MiB and its seal
const MOST_ARCHIVED: u64 = 33 << 20;

/// One slot's database, in memory until it is [saved](WatchDb::save)
pub struct WatchDb {
    db: Connection,
    /// The slot's folder
    at: PathBuf,
    keys: Arc<Keyring>,
    limits: Limits,
    /// Whether it was read from its file, and not begun empty. One that was read is held in the buffer SQLite hands
    /// back to be saved; any other is copied for it
    loaded: bool,
    /// The file it was read from or last saved to, as it was then; none where there was none
    file: Option<[i128; 4]>,
    /// Whether the slot's folder has been seen: one that was, and is gone, is not made again
    had_folder: Cell<bool>,
}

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
        let below = name.strip_prefix(RAW).unwrap_or(name);
        Archived {
            stamp: below.chars().filter(|&c| c != '/').take(20).collect(),
            name: name.to_owned(),
        }
    }
}

/// The marks of [`Opened::owed`], in the order 0.4.2 sets them
const MARKS: [&str; 7] = [
    "glucose",
    "glucose_hourly",
    "iphone_rows",
    "iphone_totals",
    "ecg",
    "workout_hr",
    "meds",
];

/// The tables as `Store.__init__` makes them, by its own statements: SQLite keeps their text
const TABLES: &str = "
        CREATE TABLE IF NOT EXISTS processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
        CREATE TABLE IF NOT EXISTS samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT,
            v3 REAL, PRIMARY KEY(type, uuid));
        CREATE INDEX IF NOT EXISTS samples_day ON samples(type, day);
        CREATE TABLE IF NOT EXISTS buckets(type TEXT, start INTEGER, end_ INTEGER, day TEXT, n INTEGER,
            avg REAL, min REAL, max REAL, total REAL, PRIMARY KEY(type, start));
        CREATE TABLE IF NOT EXISTS sleep(uuid TEXT PRIMARY KEY, end_t INTEGER, day TEXT, duration INTEGER, stages TEXT, src TEXT);
        CREATE TABLE IF NOT EXISTS exercise(uuid TEXT PRIMARY KEY, start_t INTEGER, end_t INTEGER, day TEXT, type TEXT,
            name TEXT, title TEXT, duration INTEGER, src TEXT);
        CREATE TABLE IF NOT EXISTS totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL,
            active_cal REAL, total_cal REAL, PRIMARY KEY(day, sender));
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS hae_points(key TEXT, src TEXT, t INTEGER, day TEXT, v REAL, mn REAL, mx REAL,
            PRIMARY KEY(key, src, t));
        CREATE TABLE IF NOT EXISTS hae_sleep(src TEXT, start TEXT, end_ TEXT, stage TEXT, night TEXT,
            PRIMARY KEY(src, start, stage));
        ";

/// A database that keeps one row of totals a day: each becomes the Android app's
const TOTALS: &str = "
        ALTER TABLE totals RENAME TO totals_before_1944;
        CREATE TABLE totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL,
            active_cal REAL, total_cal REAL, PRIMARY KEY(day, sender));
        INSERT INTO totals SELECT day, 'health_connect', seq, steps, distance, active_cal, total_cal
            FROM totals_before_1944;
        DROP TABLE totals_before_1944;
        ";

const GLUCOSE: &str = "CREATE TABLE IF NOT EXISTS glucose(app TEXT, src TEXT, id TEXT, t INTEGER, wall TEXT, v REAL, kind TEXT,
    PRIMARY KEY(app, src, id)) WITHOUT ROWID;";

const VITALS: &str = "CREATE TABLE IF NOT EXISTS hae_vitals(kind TEXT, src TEXT, t INTEGER, day TEXT, v REAL, v2 REAL,
            v3 REAL, PRIMARY KEY(kind, src, t));
CREATE TABLE IF NOT EXISTS cycle(app TEXT, kind TEXT, id TEXT, src TEXT, day TEXT, end_day TEXT, v TEXT,
    v2 TEXT, PRIMARY KEY(app, kind, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ecg(key TEXT PRIMARY KEY, start TEXT, meta TEXT, wave BLOB);";

const DOSES: &str = "CREATE INDEX IF NOT EXISTS samples_t ON samples(type, t);
CREATE TABLE IF NOT EXISTS hae_doses(key TEXT PRIMARY KEY, start INTEGER, row TEXT);";

/// Each column of `samples` that an older receiver's lacks
const ADDED: [(&str, &str, &str); 3] = [
    ("samples", "v3", "ALTER TABLE samples ADD COLUMN v3 REAL"),
    ("samples", "app", "ALTER TABLE samples ADD COLUMN app TEXT"),
    (
        "samples",
        "method",
        "ALTER TABLE samples ADD COLUMN method TEXT",
    ),
];

fn has_column(db: &Connection, table: &str, column: &str) -> Result<bool, StoreError> {
    let sql = "SELECT 1 FROM pragma_table_info(?1) WHERE name = ?2";
    Ok(db.prepare(sql)?.exists([table, column])?)
}

/// Makes the tables that aren't there and brings older ones to 0.4.2's, as it does on opening one; `new` is one with
/// nothing in it, which owes nothing
fn make_tables(db: &Connection, new: bool) -> Result<(), StoreError> {
    db.execute_batch(TABLES)?;
    if !has_column(db, "totals", "sender")? {
        db.execute_batch(TOTALS)?;
    }
    db.execute_batch(GLUCOSE)?;
    for (table, column, sql) in ADDED {
        if !has_column(db, table, column)? {
            db.execute_batch(sql)?;
        }
    }
    db.execute_batch(VITALS)?;
    if !has_column(db, "exercise", "hr")? {
        db.execute_batch("ALTER TABLE exercise ADD COLUMN hr TEXT")?;
    }
    db.execute_batch(DOSES)?;
    if new {
        for mark in MARKS {
            set_meta(db, mark, "1")?;
        }
    }
    Ok(())
}

fn set_meta(db: &Connection, key: &str, value: &str) -> Result<(), StoreError> {
    db.prepare_cached("INSERT OR REPLACE INTO meta VALUES(?,?)")?
        .execute([key, value])?;
    Ok(())
}

/// Sets a connection whose database is in memory so that it stays there, and within `held` bytes
fn settle(db: &Connection, held: u64) -> Result<(), StoreError> {
    // what is deleted is written over. Asked of a database again once it is read in; there is nobody to wait for
    open::every_connection(db, Duration::ZERO)?;
    db.pragma_update(None, "query_only", false)?;
    // what it sorts would else go to a file once it is large
    db.pragma_update(None, "temp_store", "MEMORY")?;
    let journal: String = db.pragma_query_value(None, "journal_mode", |row| row.get(0))?;
    if journal != "memory" {
        return Err(StoreError::Busy);
    }
    let page: i64 = db.pragma_query_value(None, "page_size", |row| row.get(0))?;
    let pages = i64::try_from(held).unwrap_or(i64::MAX) / page.max(1);
    // SQLite takes none for "as it was"
    db.query_row(
        &format!("PRAGMA max_page_count = {}", pages.max(1)),
        [],
        |_| Ok(()),
    )?;
    Ok(())
}

/// A database in memory: an empty one, or the one `bytes` are
fn in_memory(bytes: Option<&[u8]>, held: u64) -> Result<Connection, StoreError> {
    // SQLite's name for a database that is no file
    let mut db = open::quiet(Path::new(":memory:"), true)?;
    if let Some(bytes) = bytes {
        if bytes.is_empty() {
            return Err(StoreError::Damaged);
        }
        db.deserialize_read_exact("main", bytes, bytes.len(), false)?;
        // what isn't a database fails here
        db.query_row("SELECT count(*) FROM sqlite_master", [], |_| Ok(()))?;
    }
    settle(&db, held)?;
    Ok(db)
}

/// An empty buffer with room for `bytes`; SQLite's error for want of memory where there is none
fn room(bytes: usize) -> Result<Vec<u8>, StoreError> {
    let mut room = Vec::new();
    room.try_reserve_exact(bytes).map_err(|_| StoreError::Sql {
        code: ffi::SQLITE_NOMEM,
    })?;
    Ok(room)
}

/// All of a file, of at most `most` bytes: its size is asked before room is made for it
fn whole(file: File, most: u64) -> Result<Vec<u8>, StoreError> {
    let size = file.metadata()?.len();
    if size > most {
        return Err(VaultError::TooLarge.into());
    }
    let mut bytes = room(usize::try_from(size).map_err(|_| VaultError::TooLarge)?)?;
    // no further than the size that was asked, though the file grows
    file.take(size).read_to_end(&mut bytes)?;
    Ok(bytes)
}

/// Whether bytes that start a file say it is sealed, whole or as a stream
fn is_sealed(head: &[u8]) -> bool {
    head.starts_with(seal::MAGIC) || head.starts_with(stream::MAGIC)
}

/// Whether the first 8 bytes of a sealed file name a key there is. Where there is one, a seal that doesn't hold is damage;
/// else the key is what is missing (`_known_key`)
fn key_is_there(head: &[u8], keys: &Keyring) -> bool {
    let id = head.get(4..).and_then(<[u8]>::first_chunk);
    id.is_some_and(|id| keys.get(KeyId(*id)).next().is_some())
}

/// The first 8 bytes of the file `name` leads to below `folder`, or all it has
fn head_of(folder: &Held, name: &str) -> Result<Vec<u8>, StoreError> {
    let mut head = Vec::new();
    folder.file(name)?.take(8).read_to_end(&mut head)?;
    Ok(head)
}

/// What a file's bytes hold: a seal's plaintext, or the bytes themselves from before encryption, as `crypto.read_file`
fn unsealed(bytes: Vec<u8>, keys: &Keyring) -> Result<Vec<u8>, VaultError> {
    if bytes.starts_with(stream::MAGIC) {
        let mut opener = Opener::new(bytes.as_slice(), keys)?;
        let mut plain = Vec::new();
        while let Some(chunk) = opener.next_chunk()? {
            plain
                .try_reserve(chunk.len())
                .map_err(|_| VaultError::Io(ErrorKind::OutOfMemory))?;
            plain.extend_from_slice(chunk);
        }
        return Ok(plain);
    }
    if bytes.starts_with(seal::MAGIC) {
        return seal::open(keys, &bytes);
    }
    Ok(bytes)
}

fn is_missing(error: &StoreError) -> bool {
    matches!(
        error,
        StoreError::Io(ErrorKind::NotFound)
            | StoreError::Vault(VaultError::Io(ErrorKind::NotFound))
    )
}

/// Every archived upload (`raw_files`)
fn listing(at: &Held) -> Result<Listing, StoreError> {
    let (mut uploads, mut unlisted) = (Vec::new(), 0);
    // a file whose name isn't text is none of the receiver's
    let mut other = 0;
    walk(
        at,
        RAW,
        "",
        &mut |name, below| {
            if name.ends_with(".json.gz") {
                let stamp = name.chars().filter(|&c| c != '/').take(20).collect();
                uploads.push(Archived { stamp, name: below });
            }
        },
        &mut |_| {
            unlisted += 1;
            Ok(())
        },
        &mut |_: &OsStr, kind| other += u64::from(kind == Entry::Folder),
    )?;
    uploads.sort_by(|a, b| (&a.stamp, &a.name).cmp(&(&b.stamp, &b.name)));
    Ok(Listing {
        uploads,
        unlisted: unlisted + other,
    })
}

/// A slot's folder
fn slot_folder(folder: &Folder, slot: &Slot) -> Result<PathBuf, StoreError> {
    if !is_slot(&slot.0) {
        return Err(StoreError::Io(ErrorKind::InvalidInput));
    }
    Ok(match slot.0.as_str() {
        "" => folder.data().to_path_buf(),
        slot => folder.data().join("profiles").join(slot),
    })
}

/// Whether a name is that of a temporary file of the database's or of one set aside: `watch.db….<12 hex>.tmp`
fn is_temporary(name: &OsStr) -> bool {
    let random = name
        .to_str()
        .and_then(|name| name.strip_prefix(NAME)?.strip_suffix(".tmp"))
        .and_then(|stem| stem.rsplit_once('.'))
        .map(|(_, random)| random);
    random.is_some_and(|random| {
        random.len() == 12 && random.bytes().all(|byte| byte.is_ascii_hexdigit())
    })
}

/// What `watch.db` came to
enum Kept {
    Nothing,
    Whole(Connection),
    Damaged,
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
    /// An error leaves everything as it was, but where a damaged file was being set aside: what was moved by then stays
    /// moved, and the next opening does the rest. `Vault(UnknownKey)`: the file, or, where the file is damaged, an
    /// archived upload the database would be made again from, is sealed with a key that isn't there. `Vault(TooLarge)`:
    /// it is over the limit. `Refused(PlainReceiver)`: it is from before encryption, with changes in a `-wal` beside it,
    /// which 0.4.2 takes in at its start. Any other: it couldn't be read, or its tables can't be brought to 0.4.2's
    pub fn open_within(
        folder: &Folder,
        slot: &Slot,
        keys: &Arc<Keyring>,
        now: Moment,
        limits: Limits,
    ) -> Result<Opened, StoreError> {
        let at = slot_folder(folder, slot)?;
        // asked before it is read, so that one written meanwhile is not saved over
        let mut file = files::found_at(&at.join(NAME)).map(|found| found.stamp());
        let (db, found) = match Self::kept(&at, keys, limits)? {
            Kept::Whole(db) => (db, Found::Saved),
            Kept::Nothing => {
                file = None;
                (in_memory(None, limits.held)?, Found::Nothing)
            }
            Kept::Damaged => {
                let name = set_aside(&at, keys, now, limits)?;
                file = None;
                (in_memory(None, limits.held)?, Found::Damaged { name })
            }
        };
        let loaded = found == Found::Saved;
        make_tables(&db, !loaded)?;
        let db = Self {
            db,
            at,
            keys: Arc::clone(keys),
            limits,
            loaded,
            file,
            had_folder: Cell::new(false),
        };
        db.had_folder.set(db.at.is_dir());
        let mut owed = Vec::new();
        for mark in MARKS {
            if db.meta(mark)?.is_none() {
                owed.push(mark);
            }
        }
        Ok(Opened { db, found, owed })
    }

    /// Opens the database of `slot` begun empty, to be made again from the archive, beside the file there is, which stays
    /// until the first [save](WatchDb::save) takes its place. The file is opened as [`WatchDb::open`] opens it, and what
    /// it says of a deletion of cycle records that was done is carried over; `found` says what it was
    pub fn begin_anew(
        folder: &Folder,
        slot: &Slot,
        keys: &Arc<Keyring>,
        now: Moment,
    ) -> Result<Opened, StoreError> {
        let Opened {
            mut db,
            found,
            owed: _,
        } = Self::open(folder, slot, keys, now)?;
        let deleted = db.marks()?.deleted;
        db.db = in_memory(None, db.limits.held)?;
        db.loaded = false;
        make_tables(&db.db, true)?;
        if let Some(deleted) = deleted {
            set_meta(&db.db, marks::PURGED, &deleted.token)?;
            if let Some(at) = deleted.at {
                set_meta(&db.db, marks::PURGED_AT, &at)?;
            }
        }
        Ok(Opened {
            db,
            found,
            owed: Vec::new(),
        })
    }

    /// Removes the temporary files of the database in `slot`'s folder that a stop left: those last written before
    /// `started`, when this program began. Gives how many. The caller holds the folder's lock
    pub fn clear_temporaries(
        folder: &Folder,
        slot: &Slot,
        started: Moment,
    ) -> Result<u64, StoreError> {
        let held = match Held::open(&slot_folder(folder, slot)?) {
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(0),
            held => held?,
        };
        let mut cleared = 0;
        for (name, kind) in held.entries()? {
            if kind != Entry::File || !is_temporary(&name) {
                continue;
            }
            let older = name.to_str().is_some_and(|name| {
                held.found(name)
                    .is_ok_and(|found| found.modified() < started.0.div_euclid(1_000_000))
            });
            if older {
                held.remove(&name)?;
                cleared += 1;
            }
        }
        Ok(cleared)
    }

    fn kept(at: &Path, keys: &Keyring, limits: Limits) -> Result<Kept, StoreError> {
        let plain = match files::open_sealed(&at.join(NAME), keys, limits.opened) {
            Ok(plain) => plain,
            Err(error) if is_missing(&error) => return Ok(Kept::Nothing),
            // from before encryption
            Err(StoreError::Vault(VaultError::NotSealed)) => {
                let plain = whole(Held::open(at)?.file(NAME)?, limits.opened)?;
                // SQLite's name, then a page size, then the versions that write and read it: 2 is a `-wal`'s, and no
                // database in memory can be opened in it
                if plain.starts_with(b"SQLite format 3\0") && plain.get(18..20) == Some(&[2, 2]) {
                    return Err(Refusal::PlainReceiver.into());
                }
                plain
            }
            Err(StoreError::Vault(VaultError::Damaged)) => {
                let head = head_of(&Held::open(at)?, NAME)?;
                if !key_is_there(&head, keys) {
                    return Err(VaultError::UnknownKey.into());
                }
                return Ok(Kept::Damaged);
            }
            Err(error) => return Err(error),
        };
        match in_memory(Some(&plain), limits.held) {
            Ok(db) => Ok(Kept::Whole(db)),
            // no memory for it says nothing of the file
            Err(error @ StoreError::Sql { code }) if code == ffi::SQLITE_NOMEM => Err(error),
            Err(_) => Ok(Kept::Damaged),
        }
    }

    fn meta(&self, key: &str) -> Result<Option<String>, StoreError> {
        let mut asked = self
            .db
            .prepare_cached("SELECT v FROM meta NOT INDEXED WHERE k = ?1")?;
        let found: Option<Option<String>> = asked.query_row([key], |row| row.get(0)).optional()?;
        Ok(found.flatten())
    }

    /// The last time zone an upload named: a day is in it where an upload names none
    pub fn zone(&self) -> Result<Option<String>, StoreError> {
        self.meta("tz")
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
    pub fn save(&mut self, since: Moment) -> Result<(), StoreError> {
        let path = self.at.join(NAME);
        if files::found_at(&path).map(|found| found.stamp()) != self.file
            || self.had_folder.get() && !self.at.is_dir()
        {
            return Err(StoreError::Busy);
        }
        set_meta(&self.db, "saved", &since.stamp()?)?;
        self.room_to_save()?;
        let sealed = seal::seal(self.keys.current(), &self.db.serialize("main")?)?;
        files::make_folders(&self.at)?;
        self.had_folder.set(true);
        files::write_private(&path, &sealed)?;
        self.file = files::found_at(&path).map(|found| found.stamp());
        Ok(())
    }

    /// Asks for the memory a save takes, and gives it back, as what makes the copies ends the thread or the process where
    /// it is refused: the sealed text, that text after its head, and SQLite's copy of a database that was not read from
    /// a file
    fn room_to_save(&self) -> Result<(), StoreError> {
        let of = |what| self.db.pragma_query_value(None, what, |row| row.get(0));
        let (pages, page): (i64, i64) = (of("page_count")?, of("page_size")?);
        // with the seal's head and tag, and a little beside
        let each = pages.saturating_mul(page).saturating_add(1 << 20);
        let each = usize::try_from(each).unwrap_or(usize::MAX);
        let copies = if self.loaded { 2 } else { 3 };
        let mut all: [Vec<u8>; 3] = Default::default();
        for one in all.iter_mut().take(copies) {
            *one = room(each)?;
        }
        // else it may be left out, as nothing uses it
        std::hint::black_box(&all);
        Ok(())
    }

    /// Whether the slot has anything of its own: its file read, an archived upload, or an upload taken since
    pub fn own(&self) -> Result<bool, StoreError> {
        if self.loaded || !self.archived()?.uploads.is_empty() {
            return Ok(true);
        }
        let mut asked = self.db.prepare("SELECT 1 FROM processed LIMIT 1")?;
        Ok(asked.exists([])?)
    }

    /// The digests of the newest `most` uploads that are in the database, the oldest of them first (`seen_load`)
    pub fn digests(&self, most: u32) -> Result<Vec<String>, StoreError> {
        let mut asked = self
            .db
            .prepare("SELECT digest FROM processed ORDER BY rowid DESC LIMIT ?1")?;
        let rows = asked.query_map([most], |row| row.get(0))?;
        let mut newest = rows.collect::<Result<Vec<String>, _>>()?;
        newest.reverse();
        Ok(newest)
    }

    /// The slot's folder, held; none where there is none
    fn folder(&self) -> Result<Option<Held>, StoreError> {
        match Held::open(&self.at) {
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
            at => {
                let at = at?;
                self.had_folder.set(true);
                Ok(Some(at))
            }
        }
    }

    /// The slot's archived uploads; none where there is no folder yet
    pub fn archived(&self) -> Result<Listing, StoreError> {
        match self.folder()? {
            Some(at) => listing(&at),
            None => Ok(Listing::default()),
        }
    }

    /// Takes the uploads archived since ten minutes before the last save, or all of them where the database was begun
    /// empty or `from` is the whole archive; one it has already is passed over. `read` is given each payload. An upload that can't be read or written is
    /// left out and counted, as 0.4.2 leaves it out; but one sealed with a key that isn't there stops it
    /// (`Vault(UnknownKey)`), as that stops 0.4.2's start: what was taken is then not to be saved
    pub fn catch_up(
        &mut self,
        from: Begin,
        now: Moment,
        read: &mut Reader<'_>,
    ) -> Result<CaughtUp, StoreError> {
        let mut caught = CaughtUp::default();
        let saved = match from {
            Begin::LastSave => self.meta("saved")?,
            Begin::WholeArchive => None,
        };
        let since = match saved {
            Some(saved) => {
                let saved = Moment::of_stamp(&saved).ok_or(StoreError::Body {
                    table: "meta",
                    column: "v",
                })?;
                Moment(saved.0 - 600_000_000).stamp()?
            }
            // from before saves were marked, when each upload was written as it came
            None if self.loaded && from == Begin::LastSave => return Ok(caught),
            None => String::new(),
        };
        let listed = self.archived()?;
        caught.unlisted = listed.unlisted;
        for upload in listed.uploads {
            if upload.stamp < since {
                continue;
            }
            match self.fold(&upload.name, now, read)? {
                Folded::Took(Changed::Records(_)) => {
                    caught.taken += 1;
                    caught.newest = caught.newest.max(Some(upload.stamp));
                }
                Folded::Took(Changed::NotRead) => caught.unread += 1,
                Folded::Took(Changed::Nothing | Changed::Passed) => {}
                Folded::Later => {
                    caught.later += 1;
                    let came = Moment::of_stamp(&upload.stamp);
                    caught.later_since = caught.later_since.or(came);
                }
                Folded::Full => caught.full += 1,
            }
        }
        Ok(caught)
    }

    /// Takes one archived upload, by its [name](Archived::name), as [`WatchDb::take`] takes what `read` says of its
    /// payload; its digest is the payload's. An error where its key isn't there (`Vault(UnknownKey)`), or for a name
    /// that is no archived upload's
    pub fn fold(
        &mut self,
        name: &str,
        now: Moment,
        read: &mut Reader<'_>,
    ) -> Result<Folded, StoreError> {
        let mut parts = name.split('/');
        if parts.next() != Some(RAW)
            || !name.ends_with(".json.gz")
            || parts.any(|part| matches!(part, "" | "." | ".."))
        {
            return Err(StoreError::Io(ErrorKind::InvalidInput));
        }
        let zone = self.zone()?;
        let body = match self.payload(name)? {
            Payload::Read(body) => body,
            Payload::Damaged => return Ok(Folded::Took(Changed::NotRead)),
            Payload::Later => return Ok(Folded::Later),
        };
        let said = read(&body, zone.as_deref());
        let digest = hex(&Sha256::digest(&body).into());
        // on its own, so that an upload there is no room for still leaves it
        self.mark(said.tracking)?;
        match self.take(&said, &digest, now) {
            Ok(changed) => Ok(Folded::Took(changed)),
            // this upload doesn't go with a row there is
            Err(StoreError::Body { .. } | StoreError::Constraint) => {
                Ok(Folded::Took(Changed::NotRead))
            }
            Err(StoreError::Full) => Ok(Folded::Full),
            Err(error) => Err(error),
        }
    }

    /// An archived upload as it was sent
    fn payload(&self, name: &str) -> Result<Payload, StoreError> {
        let Some(at) = self.folder()? else {
            return Ok(Payload::Damaged);
        };
        // what is gone, or is no file, won't be one another time
        match at.found(name) {
            Ok(found) if !found.is_file() => return Ok(Payload::Damaged),
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Payload::Damaged),
            Err(_) => return Ok(Payload::Later),
            Ok(_) => {}
        }
        let sealed = match at
            .file(name)
            .map_err(StoreError::from)
            .and_then(|file| whole(file, MOST_ARCHIVED))
        {
            Ok(sealed) => sealed,
            Err(StoreError::Vault(VaultError::TooLarge)) => return Ok(Payload::Damaged),
            Err(_) => return Ok(Payload::Later),
        };
        // opening a value sealed whole makes what it holds beside it, which can't be refused without ending the process
        if room(sealed.len()).is_err() {
            return Ok(Payload::Later);
        }
        let packed = match unsealed(sealed, &self.keys) {
            Err(VaultError::UnknownKey) => return Err(VaultError::UnknownKey.into()),
            Err(VaultError::Io(ErrorKind::OutOfMemory)) => return Ok(Payload::Later),
            Err(_) => return Ok(Payload::Damaged),
            Ok(packed) => packed,
        };
        let mut body = Vec::new();
        let most = self.limits.upload;
        let read = MultiGzDecoder::new(packed.as_slice())
            .take(most.saturating_add(1))
            .read_to_end(&mut body);
        Ok(match read {
            Err(error) if error.kind() == ErrorKind::OutOfMemory => Payload::Later,
            Ok(_) if body.len() as u64 <= most => Payload::Read(body),
            _ => Payload::Damaged,
        })
    }
}

/// An archived upload's file as it was read
enum Payload {
    Read(Vec<u8>),
    /// It stays unreadable
    Damaged,
    /// It couldn't be read just now
    Later,
}

/// Puts a damaged `watch.db` and what is beside it under 0.4.2's name for them (`_set_aside`), each sealed: as it is, or
/// now where it wasn't. Gives the database's new name
fn set_aside(at: &Path, keys: &Keyring, now: Moment, limits: Limits) -> Result<String, StoreError> {
    let held = Held::open(at)?;
    // with an upload's key missing it couldn't be made again whole
    for Archived { name, .. } in listing(&held)?.uploads {
        // one that can't be looked at is counted as the uploads are taken
        let Ok(head) = head_of(&held, &name) else {
            continue;
        };
        if is_sealed(&head) && !key_is_there(&head, keys) {
            return Err(VaultError::UnknownKey.into());
        }
    }
    let mut moment = now;
    let aside = loop {
        let aside = format!("{NAME}.unreadable-{}", moment.stamp()?);
        // never over one that was set aside before
        if !held.has(&aside)? {
            break aside;
        }
        moment = Moment(moment.0.saturating_add(1));
    };
    // the plain ones are read before anything is moved, as they may be over the limit. The database goes last: a stop
    // part way leaves it to be set aside by the next start
    let mut moves = Vec::new();
    for suffix in ["-wal", "-shm", ""] {
        let from = format!("{NAME}{suffix}");
        let is_file = held.found(&from).is_ok_and(|found| found.is_file());
        if !is_file {
            continue;
        }
        let plain = if is_sealed(&head_of(&held, &from)?) {
            None
        } else {
            Some(whole(held.file(&from)?, limits.opened)?)
        };
        moves.push((from, format!("{aside}{suffix}"), plain));
    }
    for (from, to, plain) in moves {
        match plain {
            None => held.rename(&from, &to)?,
            Some(plain) => {
                held.write_private(&to, &seal::seal(keys.current(), &plain)?)?;
                held.remove(&from)?;
            }
        }
        files::reached("aside");
    }
    held.sync();
    Ok(aside)
}
