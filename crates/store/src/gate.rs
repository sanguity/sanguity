//! The check at the door: whether a data folder is opened, with nothing in it written.
//!
//! In this order, and the first "no" is the answer: a restore's note; `app.lock`; the database, or for want of one
//! the profiles' folders and what it left behind; its journal; its schema; the row 0.4.2 leaves once it has finished
//! starting (`ready.py`); its tables; the profiles' folders; its connected sources; the key; the pepper. What is read
//! counts only if the database's files are the same afterwards, lock or none.

use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::{self, ErrorKind, Read};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

use pycompat::json::{self, Int, Options, Value};
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension, params};
use vault::key::{KeyId, Keyring};
use vault::seal::{self, FIELD, open_field};
use vault::stream;

use crate::error::{Refusal, StoreError};
use crate::lock::{self, Found, Lock};
use crate::open::quiet;
use crate::profiles;
use crate::schema::{self, VERSION, Version};

/// What a sealed file starts with: whole, or as a stream
const SEALED_FILE: [&[u8; 4]; 2] = [seal::MAGIC, stream::MAGIC];
/// What an SQLite database starts with
const SQLITE: &[u8; 16] = b"SQLite format 3\0";

const NOTE: &str = "restore-under-way.json";
const DATABASE: &str = "sanguity.db";
/// The names a restore notes that it moves (`backup.REPLACES`)
const REPLACES: &[&str] = &[
    "sanguity.db",
    "sanguity.db-wal",
    "sanguity.db-shm",
    "profiles",
    "build",
    "languages",
];
/// Bytes read at most of a restore's note, of the ready row, of the pepper, of the sealed value the key is tried on and
/// of the marks a phone keeps: each is a few hundred
pub(crate) const MOST: i64 = 1 << 16;

/// The repairs of 0.4.2's `server/ready.py`: the names a refusal says
pub const REPAIRS: &[&str] = &[
    "profile numbers",
    "environment settings",
    "encryption",
    "record keys",
    "medication keys",
    "lab name matches",
    "lab result keys",
    "records files",
    "lab range limits",
    "settings files",
    "watch data",
    "connected sources",
    "lab names",
    "key documents",
    "corrections",
    "milestones",
    "uploaded exports",
    "uploaded health data",
];

/// What a start only reads and counts among what is left (`ready.READ`): never owed
const READ: &str = "phone upload secrets";

/// The sealed columns, `atrest.FIELDS` in its order: `documents.path` first, as the key is asked of it
pub const SEALED_COLUMNS: &[(&str, &str)] = &[
    ("documents", "path"),
    ("activity", "detail"),
    ("users", "totp_secret"),
    ("users", "totp_pending"),
    ("imports", "meta"),
    ("events", "body"),
    ("events", "detail"),
    ("events", "cost"),
    ("series", "body"),
    ("results", "body"),
    ("uploads", "manifest"),
    ("upload_files", "path"),
    ("jobs", "message"),
    ("jobs", "warnings"),
    ("jobs", "summary"),
    ("import_undos", "entry"),
    ("edits", "target_key"),
    ("edits", "other_key"),
    ("edits", "value"),
    ("labmaps", "source"),
    ("labmaps", "target"),
    ("jobs", "labs"),
    ("smart_clients", "secret"),
    ("connections", "patient"),
    ("connections", "secret"),
    ("connections", "last_error"),
    ("connections", "report"),
    ("connect_pending", "verifier"),
    ("sync_changes", "previous"),
    ("same_results", "a_key"),
    ("same_results", "b_key"),
    ("same_results", "value"),
    ("settings", "sealed"),
    ("outside_contacts", "host"),
    ("sync_skipped", "detail"),
    ("sync_removed", "row"),
    ("imports", "note"),
    ("journal", "body"),
    ("imports", "name"),
    ("share_links", "label"),
    ("share_links", "scope"),
    ("cost_marks", "target_key"),
    ("cost_marks", "value"),
    ("med_reminders", "body"),
    ("med_doses", "body"),
    ("med_entries", "body"),
    ("family_entries", "body"),
    ("labmap_changes", "value"),
    ("oidc_identities", "name"),
    ("journal_spots", "name"),
    ("cost_plans", "body"),
    ("cost_bills", "body"),
    ("notify_topics", "topic"),
    ("insurance_plans", "body"),
    ("followups", "body"),
    ("records_requests", "body"),
    ("document_text", "body"),
    ("doc_catalog", "key"),
    ("doc_catalog", "body"),
    ("doc_tags", "name"),
    ("doc_links", "body"),
    ("doc_rules", "body"),
    ("visit_preps", "body"),
    ("visit_prep_items", "body"),
    ("med_supply", "body"),
    ("look_marks", "value"),
    ("csv_maps", "mapping"),
    ("unit_choices", "value"),
    ("jobs", "units"),
    ("claim_appeals", "body"),
];

/// What a folder that passes holds
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Look {
    /// No database yet
    New,
    Settled(Settled),
    /// A phone's own data, which is not asked whether 0.4.2 has finished with it
    Phone,
}

/// Whose data a folder is taken for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Door {
    Server,
    Phone,
}

/// What 0.4.2 wrote down as it finished starting on the folder
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Settled {
    /// The version that wrote it
    pub by: Version,
    /// What the repairs left as it was, and how many
    pub left: Vec<(String, u64)>,
    /// Documents that have no hash yet
    pub documents_waiting: u64,
}

/// A folder that passed, with its lock held: the only way to a store
pub struct Passed {
    /// The ids of the keys the data was tried with, none of them a secret; none where no keys were given, which passes
    /// only where nothing is sealed
    keys: Option<Vec<KeyId>>,
    lock: Lock,
    folder: PathBuf,
    found: Look,
    restore_done: bool,
}

impl Passed {
    /// Whether these keys are the ones the data was tried with, in their order, or it was tried with none
    pub(crate) fn tried(&self, keys: &Keyring) -> bool {
        let tried = self.keys.as_ref();
        tried.is_none_or(|tried| *tried == ids(keys))
    }

    /// The lock, the folder and what is in it
    pub(crate) fn into_parts(self) -> (Lock, PathBuf, Look) {
        (self.lock, self.folder, self.found)
    }

    pub fn lock(&self) -> &Lock {
        &self.lock
    }

    /// The folder, with every link in its path followed
    pub fn folder(&self) -> &Path {
        &self.folder
    }

    pub fn found(&self) -> &Look {
        &self.found
    }

    /// A finished restore's note is there, to be tidied
    pub fn restore_done(&self) -> bool {
        self.restore_done
    }
}

impl fmt::Debug for Passed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Passed")
    }
}

/// Whether `folder` would be opened. Writes nothing. Refused as `Running` for a folder this process has open: looking
/// would open and close the database's files, which drops SQLite's locks on them
pub fn look(folder: &Path, keys: Option<&Keyring>) -> Result<Look, Refusal> {
    look_at(folder, keys, Door::Server)
}

/// [`look`] at a phone's data: [`crate::phone::enter`]
pub(crate) fn look_phone(folder: &Path, keys: &Keyring) -> Result<Look, Refusal> {
    look_at(folder, Some(keys), Door::Phone)
}

fn look_at(folder: &Path, keys: Option<&Keyring>, door: Door) -> Result<Look, Refusal> {
    let folder = real(folder)?;
    note(&folder)?;
    // held, or claimed, for as long as the look lasts
    let _held = lock::existing(&folder, lock::claim(&folder)?)?;
    Ok(judge(&folder, keys, door, || {})?.look)
}

/// Where [`enter_with`] has come to
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Moment {
    /// The database has been read, and what it said is not yet taken
    Read,
    /// The look without the lock has passed, and the lock is not yet taken
    Looked,
}

/// Looks, takes the lock, looks again. Where there is no `app.lock` it is made only for a folder that has passed
pub fn enter(folder: &Path, keys: Option<&Keyring>) -> Result<Passed, Refusal> {
    enter_with(folder, keys, Door::Server, |_| {})
}

/// [`enter`] for a phone's data: [`crate::phone::enter`]
pub(crate) fn enter_phone(folder: &Path, keys: &Keyring) -> Result<Passed, Refusal> {
    enter_with(folder, Some(keys), Door::Phone, |_| {})
}

/// [`enter`], with `between` called at each [`Moment`]
fn enter_with(
    folder: &Path,
    keys: Option<&Keyring>,
    door: Door,
    mut between: impl FnMut(Moment),
) -> Result<Passed, Refusal> {
    let folder = real(folder)?;
    note(&folder)?;
    let lock = match lock::existing(&folder, lock::claim(&folder)?)? {
        Found::Locked(lock) => lock,
        Found::NoFile(claim) => {
            judge(&folder, keys, door, || between(Moment::Read))?;
            between(Moment::Looked);
            lock::make(&folder, claim)?
        }
    };
    let judged = judge(&folder, keys, door, || between(Moment::Read))?;
    Ok(Passed {
        keys: keys.map(ids),
        lock,
        folder,
        found: judged.look,
        restore_done: judged.restore_done,
    })
}

fn ids(keys: &Keyring) -> Vec<KeyId> {
    keys.keys().map(|key| key.id()).collect()
}

struct Judged {
    look: Look,
    restore_done: bool,
}

/// The folder with every link in its path followed, once, so that what is checked is what is opened. It has to be
/// there, to be a folder, and to be one that somebody may write to
fn real(folder: &Path) -> Result<PathBuf, Refusal> {
    let folder = fs::canonicalize(folder).map_err(|_| Refusal::CannotWrite)?;
    let found = fs::metadata(&folder).map_err(|_| Refusal::CannotWrite)?;
    if !found.is_dir() || found.permissions().readonly() {
        return Err(Refusal::CannotWrite);
    }
    Ok(folder)
}

/// [`read_folder`], counting only if the database's files are the same afterwards. `read` is called before they are
/// compared
fn judge(
    folder: &Path,
    keys: Option<&Keyring>,
    door: Door,
    read: impl FnOnce(),
) -> Result<Judged, Refusal> {
    unchanged(folder, || {
        let judged = read_folder(folder, keys, door);
        read();
        judged
    })
}

/// What `read` answers, or `Busy` where the database's files are not as they were before it
fn unchanged<T>(folder: &Path, read: impl FnOnce() -> Result<T, Refusal>) -> Result<T, Refusal> {
    let before = stamps(folder);
    let answer = read();
    if stamps(folder) != before {
        return Err(Refusal::Busy);
    }
    answer
}

/// Which file, how long and when written, of the database and what lies beside it
fn stamps(folder: &Path) -> [Option<(u64, u64, i64, i64)>; 4] {
    ["", "-wal", "-shm", "-journal"].map(|suffix| {
        fs::symlink_metadata(folder.join(format!("{DATABASE}{suffix}")))
            .ok()
            .map(|found| (found.ino(), found.len(), found.mtime(), found.mtime_nsec()))
    })
}

/// Everything but the lock, in the order of the module's words
fn read_folder(folder: &Path, keys: Option<&Keyring>, door: Door) -> Result<Judged, Refusal> {
    let restore_done = note(folder)?;
    let passed = |look| Ok(Judged { look, restore_done });
    let path = folder.join(DATABASE);
    if there(&path)?.is_none() {
        never_made(folder, 0)?;
        left_behind(folder)?;
        return passed(Look::New);
    }
    header(&path)?;
    let journal = folder.join(format!("{DATABASE}-journal"));
    if there(&journal)?.is_some_and(|found| !found.is_file() || found.len() > 0) {
        return Err(Refusal::HotJournal);
    }
    let wal_waits = beside(&folder.join(format!("{DATABASE}-wal")))? > 0;
    beside(&folder.join(format!("{DATABASE}-shm")))?;
    let db = quiet(&path, wal_waits).map_err(unread)?;
    let version: i64 = db
        .query_row("PRAGMA user_version", [], |row| row.get(0))
        .map_err(failed)?;
    if version > VERSION {
        return Err(Refusal::Newer(version));
    }
    if version < VERSION {
        return Err(Refusal::Older(version));
    }
    let settled = match door {
        Door::Server => Look::Settled(ready(&db)?),
        Door::Phone => Look::Phone,
    };
    if let Some(missing) = schema::missing(&db).map_err(unread)? {
        return Err(Refusal::Missing(missing));
    }
    never_made(folder, profiles::given(&db).map_err(unread)?)?;
    let connected: i64 = db
        .query_row(
            "SELECT COUNT(*) FROM connections NOT INDEXED WHERE state IS NOT 'disconnected'",
            [],
            |row| row.get(0),
        )
        .map_err(failed)?;
    if connected > 0 {
        return Err(Refusal::ConnectedSources(connected.unsigned_abs()));
    }
    key(&db, folder, keys)?;
    pepper_there(&db)?;
    passed(settled)
}

/// Where there is no database: refused while a `-wal` or a `-journal` holds anything, or is not a plain file. SQLite
/// would delete the rows that wait there, or play them into a new database
fn left_behind(folder: &Path) -> Result<(), Refusal> {
    for suffix in ["-wal", "-journal"] {
        let found = there(&folder.join(format!("{DATABASE}{suffix}")))?;
        if found.is_some_and(|found| !found.is_file() || found.len() > 0) {
            return Err(Refusal::Leftover);
        }
    }
    Ok(())
}

/// What a failure to read the database is
fn unread(error: StoreError) -> Refusal {
    match error {
        StoreError::Busy => Refusal::Busy,
        StoreError::ReadOnly => Refusal::CannotWrite,
        // SQLITE_PERM and SQLITE_CANTOPEN, whatever their extended codes
        StoreError::Sql { code } if matches!(code & 0xff, 3 | 14) => Refusal::CannotWrite,
        _ => Refusal::Damaged,
    }
}

fn failed(error: rusqlite::Error) -> Refusal {
    unread(error.into())
}

/// What is at `path`, a link there not followed; none where nothing is
fn there(path: &Path) -> Result<Option<fs::Metadata>, Refusal> {
    match fs::symlink_metadata(path) {
        Ok(found) => Ok(Some(found)),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        Err(_) => Err(Refusal::CannotWrite),
    }
}

/// An ordinary file, opened with nothing changed: a link is not followed and a pipe not waited for
fn open_file(path: &Path, write: bool) -> io::Result<Option<File>> {
    let file = OpenOptions::new()
        .read(true)
        .write(write)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    Ok(file.metadata()?.is_file().then_some(file))
}

/// The database is an ordinary file that can be read and written, and starts as SQLite's do. It is closed again
/// before SQLite opens it: closing a file drops the locks SQLite holds on it in this process
fn header(path: &Path) -> Result<(), Refusal> {
    if !there(path)?.is_some_and(|found| found.is_file()) {
        return Err(Refusal::NotADatabase);
    }
    let file = open_file(path, true)
        .map_err(|_| Refusal::CannotWrite)?
        .ok_or(Refusal::NotADatabase)?;
    let mut start = Vec::new();
    file.take(16)
        .read_to_end(&mut start)
        .map_err(|_| Refusal::Damaged)?;
    if start != SQLITE {
        return Err(Refusal::NotADatabase);
    }
    Ok(())
}

/// How long the `-wal` or `-shm` is, 0 where there is none. SQLite would follow a link there, so it is no database
fn beside(path: &Path) -> Result<u64, Refusal> {
    let Some(found) = there(path)? else {
        return Ok(0);
    };
    if !found.is_file() {
        return Err(Refusal::NotADatabase);
    }
    open_file(path, true).map_err(|_| Refusal::CannotWrite)?;
    Ok(found.len())
}

/// Refused while a restore's note is there, but for one that says it is done and has only its tidying left, which
/// this answers true for. Read as `backup._under_way` reads it
pub(crate) fn note(folder: &Path) -> Result<bool, Refusal> {
    let path = folder.join(NOTE);
    let Some(found) = there(&path)? else {
        return Ok(false);
    };
    if !found.is_file() {
        return Err(Refusal::RestoreUnderWay);
    }
    let file = open_file(&path, false)
        .map_err(|_| Refusal::CannotWrite)?
        .ok_or(Refusal::RestoreUnderWay)?;
    let mut text = String::new();
    // cut short, or not text, it is not JSON
    if file
        .take(MOST.unsigned_abs())
        .read_to_string(&mut text)
        .is_err()
        || !says_done(&text)
    {
        return Err(Refusal::RestoreUnderWay);
    }
    Ok(true)
}

fn parse(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

fn says_done(text: &str) -> bool {
    let Some(Value::Object(note)) = parse(text) else {
        return false;
    };
    let moved = |key| match note.get(key) {
        Some(Value::Array(names)) => names
            .iter()
            .all(|name| matches!(name, Value::Str(name) if REPLACES.contains(&name.as_str()))),
        _ => false,
    };
    matches!(note.get("done"), Some(Value::Bool(true)))
        && matches!(note.get("aside"), Some(Value::Str(aside)) if set_aside(aside))
        && moved("existed")
        && moved("moved")
}

/// The name a restore gives the folder it moves today's data to (`backup.REPLACED`)
fn set_aside(name: &str) -> bool {
    let Some(mut rest) = name
        .strip_prefix("before-restore-")
        .or_else(|| name.strip_prefix("watch-restored-"))
    else {
        return false;
    };
    while let Some(shorter) = rest.strip_suffix("-1") {
        rest = shorter;
    }
    rest.len() == 15
        && rest.bytes().enumerate().all(|(at, b)| {
            if at == 8 {
                b == b'-'
            } else {
                b.is_ascii_digit()
            }
        })
}

/// The row of `ready.py`, taken by its rule
pub(crate) fn ready(db: &Connection) -> Result<Settled, Refusal> {
    // a view of that name would run what it says
    let table: bool = db
        .query_row(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'meta'",
            [],
            |row| row.get(0),
        )
        .map_err(failed)?;
    if !table {
        return Err(Refusal::NotSettled);
    }
    let text = db
        .query_row(
            "SELECT v FROM meta NOT INDEXED WHERE k = 'ready_for_0.5.0' AND octet_length(v) <= ?1",
            [MOST],
            |row| row.get::<_, rusqlite::types::Value>(0),
        )
        .optional();
    let text = match text {
        Ok(Some(rusqlite::types::Value::Text(text))) => text,
        Ok(_) => return Err(Refusal::NotSettled),
        // SQLITE_ERROR (a `meta` without these columns) and SQLITE_MISMATCH (a text that is not UTF-8): a row that
        // can't be read
        Err(error) => {
            return Err(match StoreError::from(error) {
                StoreError::Sql { code } if matches!(code & 0xff, 1 | 20) => Refusal::NotSettled,
                other => unread(other),
            });
        }
    };
    settled(&text)
}

fn settled(text: &str) -> Result<Settled, Refusal> {
    let Some(Value::Object(row)) = parse(text) else {
        return Err(Refusal::NotSettled);
    };
    let by = match row.get("by") {
        Some(Value::Str(by)) => Version::parse(by).filter(|by| *by >= Version::FIRST),
        _ => None,
    };
    let (Some(by), Some(Value::Int(Int::Small(VERSION))), Some(Value::Array(owed))) =
        (by, row.get("schema"), row.get("owed"))
    else {
        return Err(Refusal::NotSettled);
    };
    if !owed.is_empty() {
        let mut names: Vec<String> = Vec::new();
        for name in owed {
            let name = match name {
                Value::Str(name) => known(name),
                _ => UNKNOWN,
            };
            if !names.iter().any(|have| have == name) {
                names.push(name.to_owned());
            }
        }
        return Err(Refusal::Owed(names));
    }
    let mut left: Vec<(String, u64)> = Vec::new();
    if let Some(Value::Object(said)) = row.get("left") {
        for (name, many) in said.iter() {
            let Some(many) = count(many) else {
                continue;
            };
            let name = name.as_str();
            let name = if name == READ { READ } else { known(name) };
            match left.iter_mut().find(|(have, _)| have == name) {
                Some((_, sum)) => *sum = sum.saturating_add(many),
                None => left.push((name.to_owned(), many)),
            }
        }
    }
    let documents_waiting = match row.get("background") {
        Some(Value::Object(background)) => background.get("documents").and_then(count),
        _ => None,
    };
    Ok(Settled {
        by,
        left,
        documents_waiting: documents_waiting.unwrap_or(0),
    })
}

/// What a name the server hasn't is called: nothing of the row's own text goes on
const UNKNOWN: &str = "unknown";

fn known(name: &str) -> &'static str {
    let found = REPAIRS.iter().find(|&&repair| repair == name);
    found.copied().unwrap_or(UNKNOWN)
}

fn count(value: &Value) -> Option<u64> {
    match value {
        Value::Int(Int::Small(many)) => u64::try_from(*many).ok(),
        _ => None,
    }
}

/// `profiles.check_folders`: refused where `profiles/` holds folders with files that this database never made
fn never_made(folder: &Path, given: i64) -> Result<(), Refusal> {
    match profiles::unknown_folders(folder, given) {
        Ok(0) => Ok(()),
        Ok(many) => Err(Refusal::UnknownFolders(many)),
        Err(_) => Err(Refusal::CannotWrite),
    }
}

/// A value the key is tried on; none where it is too long to be one, and so is not read
type Tried = Option<String>;

/// `atrest.check_key`, with vault's strict opening and no key made. Where something is sealed there have to be keys,
/// and the pepper has to open where it is sealed text, else the first sealed document path, or else the first sealed
/// value there is
pub(crate) fn key(db: &Connection, folder: &Path, keys: Option<&Keyring>) -> Result<(), Refusal> {
    let pepper: Option<(bool, Option<String>)> = db
        .query_row(
            "SELECT ifnull(octet_length(v) > ?1, 0), \
             CASE WHEN typeof(v) = 'text' AND octet_length(v) <= ?1 THEN v END \
             FROM meta NOT INDEXED WHERE k = 'pepper'",
            [MOST],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(failed)?;
    let value: Option<Tried> = match pepper {
        Some((true, _)) => Some(None),
        Some((false, Some(pepper))) if pepper.starts_with(FIELD) => Some(Some(pepper)),
        _ => first_sealed(db)?,
    };
    let Some(keys) = keys else {
        let sealed = value.is_some() || sealed_data_file(folder);
        return if sealed { Err(Refusal::NoKey) } else { Ok(()) };
    };
    match value {
        Some(Some(value)) if open_field(keys, &value).is_ok() => Ok(()),
        Some(_) => Err(Refusal::OtherKey),
        None => Ok(()),
    }
}

/// `atrest.load_pepper`: refused where there is no pepper and a password or a recovery code is hashed with one. A new
/// one would lock their owners out
fn pepper_there(db: &Connection) -> Result<(), Refusal> {
    let lost: bool = db
        .query_row(
            "SELECT NOT EXISTS(SELECT 1 FROM meta NOT INDEXED WHERE k = 'pepper' AND v IS NOT NULL) \
             AND (EXISTS(SELECT 1 FROM users NOT INDEXED WHERE pw_hash LIKE 'pepper1:%') \
             OR EXISTS(SELECT 1 FROM recovery_codes NOT INDEXED WHERE code_hash LIKE 'h1:%'))",
            [],
            |row| row.get(0),
        )
        .map_err(failed)?;
    if lost {
        return Err(Refusal::NoPepper);
    }
    Ok(())
}

/// The first sealed value of [`SEALED_COLUMNS`], in their order
fn first_sealed(db: &Connection) -> Result<Option<Tried>, Refusal> {
    for (table, column) in SEALED_COLUMNS {
        // the filter reads no over-long value either: whatever it holds is taken as one to open
        let sql = format!(
            "SELECT CASE WHEN octet_length({column}) <= ?2 THEN {column} END FROM {table} NOT INDEXED \
             WHERE CASE WHEN octet_length({column}) <= ?2 THEN {column} GLOB ?1 \
             ELSE {column} IS NOT NULL END LIMIT 1"
        );
        let found = db
            .query_row(&sql, params![format!("{FIELD}*"), MOST], |row| {
                Ok(match row.get_ref(0)? {
                    ValueRef::Null => None,
                    // one that is not UTF-8 is tried, and does not open
                    value => Some(value.as_str().unwrap_or(FIELD).to_owned()),
                })
            })
            .optional()
            .map_err(failed)?;
        if found.is_some() {
            return Ok(found);
        }
    }
    Ok(None)
}

/// Whether a profile's `data.json`, the records of before the tables, is sealed
fn sealed_data_file(folder: &Path) -> bool {
    let Ok(profiles) = fs::read_dir(folder.join("profiles")) else {
        return false;
    };
    profiles.flatten().any(|profile| {
        let path = profile.path().join("data.json");
        let Ok(path) = fs::canonicalize(path) else {
            return false;
        };
        let mut start = [0; 4];
        open_file(&path, false)
            .ok()
            .flatten()
            .is_some_and(|mut file| file.read_exact(&mut start).is_ok())
            && SEALED_FILE.contains(&&start)
    })
}

#[cfg(test)]
#[path = "../tests/unit/gate_unchanged.rs"]
mod tests;
