//! The phone receiver's database: held in memory and saved as one sealed file, `watch.db`, as `watch/receiver.py` keeps
//! it. No plain byte of it is written anywhere: SQLite has no file here, and keeps its journal and what it sorts in
//! memory.
//!
//! Each slot has one: the receiver's own folder is slot `""`, and `profiles/<number>` in it is any other's.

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
use crate::error::StoreError;
use crate::files::{self, Entry, Folder, Held};
use crate::open;
use tables::{Slot, Taken};
use take::Changed;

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

    /// The moment a [`Moment::stamp`] says; none for any other text
    fn of_stamp(stamp: &str) -> Option<Moment> {
        if stamp.len() != 20 || !stamp.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let part = |from: usize, to: usize| stamp.get(from..to);
        let (year, month, day) = (part(0, 4)?, part(4, 6)?, part(6, 8)?);
        let date = Date::parse(&format!("{year}-{month}-{day}"))?;
        let number = |from, to| part(from, to)?.parse::<i64>().ok();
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
    /// Whether it was read from its file, and not begun empty
    loaded: bool,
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

/// An upload that can't be read
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NotRead;

/// Reads an upload's payload, as it was sent, given the last time zone known, which days are in where the upload names
/// none. None for one that holds nothing for the database, as a test upload
pub type Reader<'a> = dyn FnMut(&[u8], Option<&str>) -> Result<Option<Taken>, NotRead> + 'a;

/// What came of going through the archived uploads
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CaughtUp {
    /// The uploads that were written
    pub taken: u64,
    /// The uploads that couldn't be read or written, left out
    pub unread: u64,
    /// The folders that couldn't be listed
    pub unlisted: u64,
    /// The stamp of the newest that was written
    pub newest: Option<String>,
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

/// All of a file, of at most `most` bytes: its size is asked before room is made for it
fn whole(file: File, most: u64) -> Result<Vec<u8>, StoreError> {
    let size = file.metadata()?.len();
    if size > most {
        return Err(VaultError::TooLarge.into());
    }
    let mut bytes = Vec::new();
    bytes
        .try_reserve_exact(usize::try_from(size).map_err(|_| VaultError::TooLarge)?)
        .map_err(|_| VaultError::TooLarge)?;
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

/// An archived upload's file: when it came, and its name below the slot's folder
type Archived = (String, String);

/// Every archived upload, the oldest first, and how many folders couldn't be listed (`raw_files`)
fn archived(at: &Held) -> Result<(Vec<Archived>, u64), StoreError> {
    let (mut found, mut unlisted) = (Vec::new(), 0);
    // a file whose name isn't text is none of the receiver's
    let mut other = 0;
    walk(
        at,
        RAW,
        "",
        &mut |name, below| {
            if name.ends_with(".json.gz") {
                let stamp = name.chars().filter(|&c| c != '/').take(20).collect();
                found.push((stamp, below));
            }
        },
        &mut |_| {
            unlisted += 1;
            Ok(())
        },
        &mut |_: &OsStr, kind| other += u64::from(kind == Entry::Folder),
    )?;
    found.sort();
    Ok((found, unlisted + other))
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
        if !is_slot(&slot.0) {
            return Err(StoreError::Io(ErrorKind::InvalidInput));
        }
        let at = match slot.0.as_str() {
            "" => folder.data().to_path_buf(),
            slot => folder.data().join("profiles").join(slot),
        };
        let (db, found) = match Self::kept(&at, keys, limits)? {
            Kept::Whole(db) => (db, Found::Saved),
            Kept::Nothing => (in_memory(None, limits.held)?, Found::Nothing),
            Kept::Damaged => {
                let name = set_aside(&at, keys, now, limits)?;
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
        };
        let mut owed = Vec::new();
        for mark in MARKS {
            if db.meta(mark)?.is_none() {
                owed.push(mark);
            }
        }
        Ok(Opened { db, found, owed })
    }

    fn kept(at: &Path, keys: &Keyring, limits: Limits) -> Result<Kept, StoreError> {
        let plain = match files::open_sealed(&at.join(NAME), keys, limits.opened) {
            Ok(plain) => plain,
            Err(error) if is_missing(&error) => return Ok(Kept::Nothing),
            // from before encryption
            Err(StoreError::Vault(VaultError::NotSealed)) => {
                whole(Held::open(at)?.file(NAME)?, limits.opened)?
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
    /// there or the new one, and beside it at most a temporary file of sealed bytes
    pub fn save(&mut self, now: Moment) -> Result<(), StoreError> {
        set_meta(&self.db, "saved", &now.stamp()?)?;
        let sealed = seal::seal(self.keys.current(), &self.db.serialize("main")?)?;
        files::make_folders(&self.at)?;
        files::write_private(&self.at.join(NAME), &sealed)
    }

    /// Takes the uploads archived since ten minutes before the last save, or all of them where the database was begun
    /// empty; one it has already is passed over. `read` is given each payload. An upload that can't be read is left out
    /// and counted, as 0.4.2 leaves it out; but one sealed with a key that isn't there stops it (`Vault(UnknownKey)`), as
    /// that stops 0.4.2's start, and so does a database with no more room (`Full`): what was taken is then not to be saved
    pub fn catch_up(&mut self, now: Moment, read: &mut Reader<'_>) -> Result<CaughtUp, StoreError> {
        let mut caught = CaughtUp::default();
        let since = match self.meta("saved")? {
            Some(saved) => {
                let saved = Moment::of_stamp(&saved).ok_or(StoreError::Body {
                    table: "meta",
                    column: "v",
                })?;
                Moment(saved.0 - 600_000_000).stamp()?
            }
            // from before saves were marked, when each upload was written as it came
            None if self.loaded => return Ok(caught),
            None => String::new(),
        };
        let at = match Held::open(&self.at) {
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(caught),
            at => at?,
        };
        let (uploads, unlisted) = archived(&at)?;
        caught.unlisted = unlisted;
        for (stamp, name) in uploads {
            if stamp < since {
                continue;
            }
            let zone = self.zone()?;
            let Some(body) = self.payload(&at, &name)? else {
                caught.unread += 1;
                continue;
            };
            let taken = match read(&body, zone.as_deref()) {
                Ok(Some(taken)) => taken,
                Ok(None) => continue,
                Err(NotRead) => {
                    caught.unread += 1;
                    continue;
                }
            };
            let digest = hex(&Sha256::digest(&body).into());
            match self.take(&taken, &digest, now) {
                Ok(Changed::Nothing) => {}
                Ok(Changed::Records(_)) => {
                    caught.taken += 1;
                    caught.newest = caught.newest.max(Some(stamp));
                }
                // this upload doesn't go with a row there is
                Err(StoreError::Body { .. } | StoreError::Constraint) => caught.unread += 1,
                Err(error) => return Err(error),
            }
        }
        Ok(caught)
    }

    /// An archived upload as it was sent; none where it can't be read. An error where its key isn't there
    fn payload(&self, at: &Held, name: &str) -> Result<Option<Vec<u8>>, StoreError> {
        let Ok(sealed) = at
            .file(name)
            .map_err(StoreError::from)
            .and_then(|file| whole(file, MOST_ARCHIVED))
        else {
            return Ok(None);
        };
        let packed = match unsealed(sealed, &self.keys) {
            Err(VaultError::UnknownKey) => return Err(VaultError::UnknownKey.into()),
            Err(_) => return Ok(None),
            Ok(packed) => packed,
        };
        let mut body = Vec::new();
        let most = self.limits.upload;
        let read = MultiGzDecoder::new(packed.as_slice())
            .take(most.saturating_add(1))
            .read_to_end(&mut body);
        Ok((read.is_ok() && body.len() as u64 <= most).then_some(body))
    }
}

/// Puts a damaged `watch.db` and what is beside it under 0.4.2's name for them (`_set_aside`), each sealed: as it is, or
/// now where it wasn't. Gives the database's new name
fn set_aside(at: &Path, keys: &Keyring, now: Moment, limits: Limits) -> Result<String, StoreError> {
    let held = Held::open(at)?;
    // with an upload's key missing it couldn't be made again whole
    for (_, name) in archived(&held)?.0 {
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
