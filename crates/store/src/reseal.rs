//! The pepper at the start, and sealing again under a new key (`atrest.load_pepper`, `atrest.seal_everything`).
//!
//! A value or a file is written again only where it opens with a key of the ring that is not the current one. What was
//! never sealed, and what does not open, stays as it is and is counted. A thing under a key that the ring lacks is one
//! row, one file or one mark, the repairs' notes being one together: two of them under one key stop a server's start
//! before anything is written here, as the key file is then not whole.
//!
//! Each step is saved on its own, so a stop leaves some under the old key and the rest under the new, and the next
//! start goes on. The old keys have to stay until a run has ended.

use std::collections::btree_map::Entry;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs::File;
use std::io::{self, ErrorKind};
use std::path::{Path, PathBuf};

use pycompat::json::{self, Options, Value};
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension, params};
use vault::base;
use vault::error::VaultError;
use vault::key::{KeyId, Keyring};
use vault::password::Pepper;
use vault::seal::{self, FIELD, field_needs_resealing};
use vault::stream::{self, ResealError};
use zeroize::Zeroizing;

use crate::backup::read::{self, Limits, MOST_TEXT};
use crate::error::{Refusal, StoreError};
use crate::files::{self, AppFile, Held, Listed, Roots, reached};
use crate::open::Store;
use crate::rows::sealed_columns;
use crate::sealed::{Place, key_of, open_text, sealed_again};

/// What a resealing did
#[must_use]
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Resealed {
    /// Values written again
    pub fields: u64,
    /// Files written again
    pub files: u64,
    /// Rows, files and marks holding something that can't be opened, left as it was
    pub left: u64,
    /// Values and files that were never sealed, left as they were
    pub plain: u64,
}

/// Rows of one column read, and saved, at a time: no more than this many, and none past the one that brings their text
/// to [`BATCH_BYTES`]
const BATCH: usize = 500;
const BATCH_BYTES: usize = 8 << 20;
/// How often a value or a file that changes while it is sealed again is looked at, before it is left
const TRIES: u32 = 3;
/// How often the files are listed where some were gone by the time they were taken
const ROUNDS: u32 = 3;
/// What is counted where some were gone each time
const FILES_MOVED: &str = "files moved meanwhile";

pub(crate) const PEPPER: &str = "pepper";
/// The sealed marks of `meta` but the pepper, in the order of `seal_everything`
pub(crate) const MARKS: [&str; 10] = [
    "oidc.secret",
    "notify.token",
    "notify.token_env",
    "outside.proxy_password",
    "oidc.secret_env",
    "outside.proxy_password_env",
    "offsite.secret",
    "offsite.recovery",
    "offsite.keys",
    "offsite.hostkey",
];
/// The phone's backup password: one that can't be read stops nothing and is not counted, as the person can turn it off
const PHONE_PASSWORD: &str = "phone.password";
/// The start-up repairs' notes, counted together as one thing where one of them does not open
const NOTES: [&str; 4] = [
    "fhir_stamped_moves",
    "cycle_refused",
    "cycle_owed",
    "cycle_restored",
];
/// Where cycle tracking sets aside the values of its notes that it could not read: each a plain JSON list of sealed
/// values. What of them does not open is counted with the notes, and stops no start
const ASIDE: [&str; 3] = [
    "cycle_refused_unread",
    "cycle_owed_unread",
    "cycle_restored_unread",
];
/// The longest set-aside note that is read: a backup with a longer one is refused, and one that is in a folder already
/// is left as it is
pub(crate) const ASIDE_MOST: usize = 1 << 20;
/// What the notes are called where they are counted: together they are one thing
const THE_NOTES: &str = "the repairs' notes";
/// The one column whose sealed JSON holds sealed values: a row taken out, as it was
const NESTED: (&str, &str) = ("sync_removed", "row");

/// The install's pepper, 32 random bytes sealed in `meta`. A new database is made with one (`Store::open`); one is made
/// here only where the database has none and no account, profile or recovery code, so nothing was ever hashed with one: where it is gone from a database that has, `NoPepper`. It is never
/// replaced, and one that does not open is an error.
///
/// Passwords and recovery codes are hashed with it, and so are the keys that records are looked up by: corrections,
/// records marked as the same, the column choices of spreadsheets, lab name matches, documents' contents and the
/// documents' catalogue
pub fn pepper(store: &Store) -> Result<Pepper, StoreError> {
    let stored = store.read(|read| read.meta(PEPPER))?;
    if stored.is_none() {
        reached("no_pepper");
        make_pepper(store)?;
    }
    let written = store.read(|read| read.meta_sealed(PEPPER))?;
    let written = Zeroizing::new(written.ok_or(Refusal::NoPepper)?);
    let bytes = base::decode_lenient(written.as_bytes()).map(Zeroizing::new);
    let bytes = bytes.and_then(|bytes| <[u8; 32]>::try_from(bytes.as_slice()).ok());
    bytes.map(Pepper::from_bytes).ok_or(StoreError::Body {
        table: "meta",
        column: "v",
    })
}

fn make_pepper(store: &Store) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            // asked under the write lock: another may just have made one
            if write.meta(PEPPER)?.is_some() {
                return Ok(());
            }
            let used: bool = write.db()?.query_row(
                "SELECT EXISTS(SELECT 1 FROM users NOT INDEXED) OR EXISTS(SELECT 1 FROM profiles NOT INDEXED) \
                 OR EXISTS(SELECT 1 FROM recovery_codes NOT INDEXED)",
                [],
                |row| row.get(0),
            )?;
            if used {
                return Err(Refusal::NoPepper.into());
            }
            write.meta_sealed_set(PEPPER, Some(&new_pepper()?))
        },
    )?;
    Ok(())
}

/// A new pepper, as `meta` has it before it is sealed
pub(crate) fn new_pepper() -> Result<Zeroizing<String>, StoreError> {
    let mut bytes = Zeroizing::new([0; 32]);
    getrandom::fill(&mut *bytes).map_err(|_| VaultError::NoRandom)?;
    Ok(Zeroizing::new(base::encode(&*bytes)))
}

/// Seals again, with the current key, whatever another key of the ring sealed: the pepper first, in a transaction of
/// its own, then every sealed column, the other sealed marks, and the files of `profiles/` and of the setup build.
/// `progress` is told the counts after each step that saved something. A run that finds nothing to do writes nothing.
/// `left` is 0 only where everything under the two folders was listed, looked at and, where sealed, opened. The files
/// are listed inside a write of the store, and again where one was gone by the time it was taken.
///
/// `build` is where the setup build is written: `build/` in the data folder, or where the install says. A new file is
/// put in place inside a write of the store, and only where the old one is as it was read, so whoever writes a file
/// while holding a write of the store is never written over. `Refused(Running)` for a command beside the app. A server
/// is refused as `OtherKey`, nothing written, where the ring is not whole
pub fn reseal(
    store: &Store,
    build: &Path,
    progress: impl FnMut(&Resealed),
) -> Result<Resealed, StoreError> {
    if store.beside.is_some() {
        return Err(Refusal::Running.into());
    }
    // what is listed, looked at and written is reached from here, whatever takes its place meanwhile
    let roots = Roots::open(&store.folder)?;
    if !store.phone {
        whole_ring(store, &roots, &list(store, &roots, build)?.files)?;
    }
    let mut run = Run {
        store,
        roots: &roots,
        done: Resealed::default(),
        left: HashSet::new(),
        counted: HashSet::new(),
        progress,
    };
    // first: a command beside the app tries its key on the pepper before it writes
    run.mark(PEPPER, Some("meta pepper"))?;
    // listed only now: a command still on an older key can have added a file until here
    let mut listed = list(store, &roots, build)?;
    reached("listed");
    for (table, column, _) in sealed_columns() {
        run.column(Place { table, column })?;
    }
    for name in MARKS {
        run.mark(name, Some(&format!("meta {name}")))?;
    }
    for name in NOTES.into_iter().chain(ASIDE) {
        run.mark(name, Some(THE_NOTES))?;
    }
    run.mark(PHONE_PASSWORD, None)?;
    let mut round = 1;
    while run.files(&listed)? {
        if round == ROUNDS {
            run.leave(FILES_MOVED.to_owned());
            break;
        }
        round += 1;
        listed = list(store, &roots, build)?;
        reached("listed");
    }
    for top in roots.replaced() {
        run.leave(format!("folder {}", top.display()));
    }
    Ok(run.done)
}

/// The app's files as they are between two writes of the store, so that no profile's deletion is half done: names
/// alone, no file is read
fn list(store: &Store, roots: &Roots, build: &Path) -> Result<Listed, StoreError> {
    let listed = store.write(
        |_| Ok::<_, StoreError>(()),
        |_| {
            reached("listing");
            Ok::<_, StoreError>(files::app_files(roots, &store.folder, build))
        },
    )?;
    Ok(listed.value)
}

/// Refuses where one key that the ring lacks sealed two things: reads only
fn whole_ring(store: &Store, roots: &Roots, files: &[AppFile]) -> Result<(), StoreError> {
    let mut keys = Keys::new(&store.keys);
    store.read(|read| keys.database(read.db))?;
    // what 0.4.2 passes over may be under a key it reported as needed no more
    for file in files.iter().filter(|file| !file.passed) {
        // one that can't be read is met again, and answered for there
        let Ok(held) = file.folder() else {
            continue;
        };
        reached(&format!("peek {}", file.path.display()));
        if !roots.names_database(&held, file.name())
            && let Ok(Some((start, _))) =
                stream::peek_in(held.handle(), file.name(), &|open| roots.keeps_open(open))
        {
            keys.file(&file.path, &start);
        }
    }
    if keys.not_whole() {
        return Err(Refusal::OtherKey.into());
    }
    Ok(())
}

/// The most keys that may be lacked: an install loses one key, or the few of its changes
const MOST_LOST: usize = 100;

/// What is sealed, as the things it is counted in, and the keys those are under. A start, a check and a restore ask it
/// of a database and its files alike. A thing is one row, one file or one mark, the repairs' notes being one together.
/// What a start is never stopped by is no thing: the phone's backup password, the values set aside from the notes and
/// those inside a removed row
#[derive(Clone)]
pub(crate) struct Keys<'k> {
    ring: &'k Keyring,
    /// The first thing met under each key the ring lacks, by the key's id: of [`MOST_LOST`] keys
    lacking: BTreeMap<[u8; 4], String>,
    not_whole: bool,
    older: bool,
}

impl<'k> Keys<'k> {
    pub(crate) fn new(ring: &'k Keyring) -> Self {
        Self {
            ring,
            lacking: BTreeMap::new(),
            not_whole: false,
            older: false,
        }
    }

    /// One key lacked sealed two things, or more than [`MOST_LOST`] keys are lacked: no start takes that
    pub(crate) fn not_whole(&self) -> bool {
        self.not_whole
    }

    /// Something is under a key of the ring that isn't the current one
    pub(crate) fn older(&self) -> bool {
        self.older
    }

    /// Something under `id`, in `thing`; none for what stops no start
    fn saw(&mut self, id: Option<KeyId>, thing: Option<&str>) {
        let Some(id) = id else { return };
        if self.ring.get(id).next().is_some() {
            self.older |= self.ring.current().id() != id;
            return;
        }
        let Some(thing) = thing else { return };
        let full = self.lacking.len() >= MOST_LOST;
        match self.lacking.entry(id.0) {
            Entry::Occupied(first) => self.not_whole |= first.get() != thing,
            Entry::Vacant(_) if full => self.not_whole = true,
            Entry::Vacant(place) => {
                place.insert(thing.to_owned());
            }
        }
    }

    /// A file of `profiles/` or of the build folder, at `path`, by how it starts
    pub(crate) fn file(&mut self, path: &Path, start: &[u8]) {
        self.saw(file_key(start), Some(&format!("file {}", path.display())));
    }

    /// A file that stops no start, which a resealing all the same seals again where it is under an older key
    pub(crate) fn passed(&mut self, start: &[u8]) {
        self.saw(file_key(start), None);
    }

    /// Every sealed value of the database
    pub(crate) fn database(&mut self, db: &Connection) -> Result<(), StoreError> {
        for (table, column, _) in sealed_columns() {
            let place = Place { table, column };
            let sql = format!(
                "SELECT rowid, \"{column}\" FROM \"{table}\" NOT INDEXED WHERE \"{column}\" GLOB '{FIELD}*'"
            );
            let mut statement = db.prepare(&sql)?;
            let mut rows = statement.query([])?;
            while let Some(row) = rows.next()? {
                let rowid: i64 = row.get(0)?;
                let Ok(stored) = row.get_ref(1)?.as_str() else {
                    continue;
                };
                self.saw(key_of(stored), Some(&format!("{table} {rowid}")));
                if (table, column) == NESTED
                    && let Ok(text) = open_text(place, self.ring, stored).map(Zeroizing::new)
                {
                    for value in of_removed_row(&text).unwrap_or_default() {
                        self.saw(key_of(&value), None);
                    }
                }
            }
        }
        let mut statement = db.prepare("SELECT v FROM meta NOT INDEXED WHERE k = ?1")?;
        let marks = [PEPPER].into_iter().chain(MARKS).chain(NOTES);
        for name in marks.chain([PHONE_PASSWORD]).chain(ASIDE) {
            // one that is no text holds no key's id
            let stored = statement
                .query_row([name], |row| {
                    Ok(row.get_ref(0)?.as_str().ok().map(str::to_owned))
                })
                .optional()?
                .flatten();
            let Some(stored) = stored else { continue };
            if ASIDE.contains(&name) {
                if stored.len() > ASIDE_MOST {
                    continue;
                }
                for value in set_aside_values(&stored) {
                    self.saw(key_of(&value), None);
                }
                continue;
            }
            let thing = match name {
                PHONE_PASSWORD => None,
                name if NOTES.contains(&name) => Some(THE_NOTES.to_owned()),
                name => Some(format!("meta {name}")),
            };
            self.saw(key_of(&stored), thing.as_deref());
        }
        Ok(())
    }
}

/// Whether a note or a list of the database is longer than is read: a set-aside note, or the slots asked to be deleted,
/// of more than `values` values
pub(crate) fn too_long(db: &Connection, deleted: &str, values: usize) -> Result<bool, StoreError> {
    let mut statement =
        db.prepare("SELECT v FROM meta NOT INDEXED WHERE k = ?1 AND octet_length(v) > ?2")?;
    for name in ASIDE {
        if statement.exists(params![name, i64::try_from(ASIDE_MOST).unwrap_or(i64::MAX)])? {
            return Ok(true);
        }
    }
    if statement.exists(params![
        deleted,
        i64::try_from(MOST_TEXT).unwrap_or(i64::MAX)
    ])? {
        return Ok(true);
    }
    let mut statement = db.prepare("SELECT v FROM meta NOT INDEXED WHERE k = ?1")?;
    let text = statement
        .query_row([deleted], |row| {
            Ok(row.get_ref(0)?.as_str().ok().map(str::to_owned))
        })
        .optional()?
        .flatten();
    Ok(text.is_some_and(|text| !read::parsable(&text, values)))
}

/// The sealed values of a text set aside: those of a plain list, or else the one value it is
fn set_aside_values(stored: &str) -> Vec<String> {
    match parsed(stored) {
        Some(Value::Array(list)) => list.iter().filter_map(text_of).collect(),
        _ => vec![stored.to_owned()],
    }
}

fn sealed_file(start: &[u8]) -> bool {
    start.starts_with(seal::MAGIC) || start.starts_with(stream::MAGIC)
}

/// The id of the key that a file starting so says it was sealed with
fn file_key(start: &[u8]) -> Option<KeyId> {
    let id = start.get(4..8).filter(|_| sealed_file(start))?;
    id.try_into().ok().map(KeyId)
}

/// What is to become of one stored text
#[derive(Default)]
struct Again {
    /// The text to put in its place
    new: Option<String>,
    /// Something of it does not open
    left: bool,
    plain: bool,
}

impl Again {
    fn left() -> Self {
        Self {
            left: true,
            ..Self::default()
        }
    }
}

fn again(place: Place, ring: &Keyring, stored: &str) -> Again {
    if !stored.starts_with(FIELD) {
        return Again {
            plain: true,
            ..Again::default()
        };
    }
    let nested = (place.table, place.column) == NESTED;
    if !nested && !field_needs_resealing(ring, stored) {
        return Again::default();
    }
    let mut left = false;
    let resealed = sealed_again(place, ring, stored, |text| {
        if !nested {
            return None;
        }
        let Some(values) = of_removed_row(text) else {
            left = text.contains(FIELD);
            return None;
        };
        let (written, unopened) = inner(place, ring, text, &values);
        left = unopened;
        written
    });
    match resealed {
        Ok(new) => Again {
            new,
            left,
            plain: false,
        },
        // damage under the current key needs no old key, and is not counted
        Err(_) => Again {
            left: field_needs_resealing(ring, stored),
            ..Again::default()
        },
    }
}

/// [`again`] of what cycle tracking set aside: a plain JSON list of sealed values, or, where it is not a list, the one
/// value it is. A text that is neither and holds a sealed value is left
fn set_aside(place: Place, ring: &Keyring, stored: &str) -> Again {
    if !matches!(parsed(stored), Some(Value::Array(_))) {
        if !stored.starts_with(FIELD) && stored.contains(FIELD) {
            return Again::left();
        }
        return again(place, ring, stored);
    }
    let values = set_aside_values(stored);
    let (written, left) = inner(place, ring, stored, &values);
    Again {
        new: written.map(|written| written.to_string()),
        left,
        plain: false,
    }
}

fn parsed(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    if !read::parsable(text, Limits::server().values) {
        return None;
    }
    json::read(text, &options).ok().map(|read| read.value)
}

fn text_of(value: &Value) -> Option<String> {
    match value {
        Value::Str(text) => Some(text.clone()),
        _ => None,
    }
}

/// The values of a removed row in the places where 0.4.2 puts sealed ones: its `body`, `detail` and `cost`, each of its
/// `results`, and the second item of each entry of `_changes`. Whatever else it holds is a record's own text. None
/// where the text is no JSON object
fn of_removed_row(text: &str) -> Option<Vec<String>> {
    let Some(Value::Object(row)) = parsed(text) else {
        return None;
    };
    let list = |name| match row.get(name) {
        Some(Value::Array(list)) => list.as_slice(),
        _ => &[],
    };
    let changes = list("_changes").iter().filter_map(|change| match change {
        Value::Array(entry) => entry.get(1),
        _ => None,
    });
    let fields = ["body", "detail", "cost"]
        .into_iter()
        .filter_map(|name| row.get(name));
    let all = fields.chain(list("results")).chain(changes);
    Some(all.filter_map(text_of).collect())
}

/// `text`, a JSON text, with each of `values`, strings of it, that another key sealed sealed again where it stands,
/// every other byte as it was; none where there is no such value. And whether one of them needs an older key and does
/// not open
fn inner(
    place: Place,
    ring: &Keyring,
    text: &str,
    values: &[String],
) -> (Option<Zeroizing<String>>, bool) {
    let mut new: HashMap<&str, String> = HashMap::new();
    let mut left = false;
    for value in values.iter().filter(|value| value.starts_with(FIELD)) {
        match sealed_again(place, ring, value, |_| None) {
            Ok(Some(sealed)) => {
                new.insert(value, sealed);
            }
            Ok(None) => {}
            Err(_) => left |= field_needs_resealing(ring, value),
        }
    }
    if new.is_empty() {
        return (None, left);
    }
    // a sealed value has no quote and nothing that is escaped in it, so it is all that is between two of them
    let mut met: HashSet<&str> = HashSet::new();
    let parts: Vec<&str> = text
        .split('"')
        .map(|part| match new.get_key_value(part) {
            Some((&old, sealed)) => {
                met.insert(old);
                sealed.as_str()
            }
            None => part,
        })
        .collect();
    // one that is not written so was not replaced
    left |= met.len() < new.len();
    (Some(Zeroizing::new(parts.join("\""))), left)
}

/// A row as it was read: its `rowid`, and the text in the column, none where it holds no text
type Found = (i64, Option<Result<String, ()>>);

/// Why a file was not sealed again: its own trouble, or the store's
enum Failed {
    File(ResealError),
    Store(StoreError),
}

/// What became of one file
enum Took {
    Done,
    /// Changed while it was sealed again
    Changed,
    /// Listed, and no longer there
    Gone,
}

impl From<ResealError> for Failed {
    fn from(error: ResealError) -> Self {
        Self::File(error)
    }
}

impl From<StoreError> for Failed {
    fn from(error: StoreError) -> Self {
        Self::Store(error)
    }
}

struct Run<'a, P> {
    store: &'a Store,
    roots: &'a Roots,
    done: Resealed,
    /// The names of what is left
    left: HashSet<String>,
    /// The files counted as written again or as never sealed
    counted: HashSet<PathBuf>,
    progress: P,
}

impl<P: FnMut(&Resealed)> Run<'_, P> {
    fn leave(&mut self, name: String) {
        if self.left.insert(name) {
            self.done.left += 1;
        }
    }

    /// One mark of `meta`; `told` is what it is counted as where it is left, none for one that is not counted
    fn mark(&mut self, name: &str, told: Option<&str>) -> Result<(), StoreError> {
        let place = Place {
            table: "meta",
            column: "v",
        };
        for _ in 0..TRIES {
            let stored = match self.store.read(|read| read.meta(name)) {
                Ok(Some(stored)) => stored,
                // one that is no text is left, as 0.4.2 leaves it
                Ok(None) | Err(StoreError::Body { .. }) => return Ok(()),
                Err(error) => return Err(error),
            };
            reached(&format!("read meta.{name}"));
            if ASIDE.contains(&name) && stored.len() > ASIDE_MOST {
                if let Some(told) = told {
                    self.leave(told.to_owned());
                }
                return Ok(());
            }
            let found = if ASIDE.contains(&name) {
                set_aside(place, &self.store.keys, &stored)
            } else {
                again(place, &self.store.keys, &stored)
            };
            if let Some(told) = told.filter(|_| found.left) {
                self.leave(told.to_owned());
            }
            if let Some(new) = found.new {
                let saved = self.store.write(
                    |_| Ok::<_, StoreError>(()),
                    |write| {
                        Ok::<_, StoreError>(write.db()?.execute(
                            "UPDATE meta NOT INDEXED SET v = ?3 WHERE k = ?1 AND v IS ?2",
                            params![name, stored, new],
                        )?)
                    },
                )?;
                // written meanwhile: read again
                if saved.value == 0 {
                    continue;
                }
                self.done.fields += 1;
                (self.progress)(&self.done);
            }
            self.done.plain += u64::from(found.plain && told.is_some());
            return Ok(());
        }
        if let Some(told) = told {
            self.leave(told.to_owned());
        }
        Ok(())
    }

    fn column(&mut self, place: Place) -> Result<(), StoreError> {
        let Place { table, column } = place;
        let select = format!(
            "SELECT rowid, \"{column}\" FROM \"{table}\" NOT INDEXED \
             WHERE rowid >= ?1 AND \"{column}\" IS NOT NULL ORDER BY rowid LIMIT {BATCH}"
        );
        let update = format!(
            "UPDATE \"{table}\" NOT INDEXED SET \"{column}\" = ?3 WHERE rowid = ?1 AND \"{column}\" IS ?2"
        );
        let mut from = Some(i64::MIN);
        let mut tries = 0;
        while let Some(first) = from {
            let (rows, bytes) = self.store.read(|read| {
                let mut statement = read.db.prepare(&select)?;
                let mut rows = statement.query([first])?;
                let (mut found, mut bytes): (Vec<Found>, usize) = (Vec::new(), 0);
                while bytes < BATCH_BYTES
                    && let Some(row) = rows.next()?
                {
                    let value = match row.get_ref(1)? {
                        value @ ValueRef::Text(text) => {
                            bytes = bytes.saturating_add(text.len());
                            Some(value.as_str().map(str::to_owned).map_err(drop))
                        }
                        _ => None,
                    };
                    found.push((row.get(0)?, value));
                }
                Ok::<_, StoreError>((found, bytes))
            })?;
            let next = rows
                .last()
                .filter(|_| rows.len() == BATCH || bytes >= BATCH_BYTES)
                .and_then(|(rowid, _)| rowid.checked_add(1));
            reached(&format!("read {table}.{column}"));
            let mut changes = Vec::new();
            let mut plain = 0;
            for (rowid, value) in rows {
                let found = match &value {
                    Some(Ok(stored)) => again(place, &self.store.keys, stored),
                    Some(Err(())) => Again::left(),
                    None => continue,
                };
                plain += u64::from(found.plain);
                if found.left {
                    self.leave(format!("{table} {rowid}"));
                }
                if let (Some(new), Some(Ok(stored))) = (found.new, value) {
                    changes.push((rowid, stored, new));
                }
            }
            let mut missed = Vec::new();
            if !changes.is_empty() {
                missed = self
                    .store
                    .write(
                        |_| Ok::<_, StoreError>(()),
                        |write| {
                            let mut statement = write.db()?.prepare(&update)?;
                            let mut missed = Vec::new();
                            for (rowid, stored, new) in &changes {
                                // only where it is still what was read
                                if statement.execute(params![rowid, stored, new])? == 0 {
                                    missed.push(*rowid);
                                }
                            }
                            Ok::<_, StoreError>(missed)
                        },
                    )?
                    .value;
                let written = changes.len().saturating_sub(missed.len());
                self.done.fields += u64::try_from(written).unwrap_or_default();
                (self.progress)(&self.done);
            }
            // written or removed meanwhile: the batch is read again, where what was saved is now current
            if !missed.is_empty() {
                tries += 1;
                if tries < TRIES {
                    continue;
                }
                for rowid in missed {
                    self.leave(format!("{table} {rowid}"));
                }
            }
            self.done.plain += plain;
            tries = 0;
            from = next;
        }
        Ok(())
    }

    /// The files of one listing. True where one of them was gone
    fn files(&mut self, listed: &Listed) -> Result<bool, StoreError> {
        for path in &listed.missed {
            self.leave(format!("file {}", path.display()));
        }
        let mut gone = false;
        for file in &listed.files {
            gone |= self.file(file)?;
        }
        Ok(gone)
    }

    /// One file, looked at again where it changes meanwhile. True where it was gone
    fn file(&mut self, file: &AppFile) -> Result<bool, StoreError> {
        for _ in 0..TRIES {
            match self.file_once(file)? {
                Took::Done => return Ok(false),
                Took::Gone => return Ok(true),
                Took::Changed => {}
            }
        }
        self.leave(format!("file {}", file.path.display()));
        Ok(false)
    }

    /// One file, as `seal_everything` takes it: watch data that can't be looked at or read stops no start
    fn file_once(&mut self, file: &AppFile) -> Result<Took, StoreError> {
        let store = self.store;
        let name = || format!("file {}", file.path.display());
        if file.link {
            self.leave(name());
            return Ok(Took::Done);
        }
        // the folder it is in is held from here: the file is looked at, read and written there
        let held = match file.folder() {
            Ok(held) => held,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Took::Gone),
            // a link, or a file, where a folder on the way to it was
            Err(error) if no_folder(&error) => {
                self.leave(name());
                return Ok(Took::Done);
            }
            // on a server, a folder that can't be entered stops the start, watch data's too
            Err(_) if file.watch && store.phone => {
                self.leave(name());
                return Ok(Took::Done);
            }
            Err(error) => return Err(error.into()),
        };
        // never opened, under whatever name: passed over as where it is listed
        if self.roots.names_database(&held, file.name()) {
            return Ok(Took::Done);
        }
        let roots = self.roots;
        let own = |open: &File| roots.keeps_open(open);
        let start = match stream::peek_in(held.handle(), file.name(), &own) {
            Ok(Some((start, _))) => start,
            // no ordinary file any more: a link, say, put there since it was listed
            Ok(None) => {
                self.leave(name());
                return Ok(Took::Done);
            }
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Took::Gone),
            // on a server, a folder that can't be entered stops the start all the same
            Err(_) if file.watch && (store.phone || in_reach(&held, file)) => {
                self.leave(name());
                return Ok(Took::Done);
            }
            Err(error) => return Err(error.into()),
        };
        if !sealed_file(&start) {
            if self.counted.insert(file.path.clone()) {
                self.done.plain += 1;
            }
            return Ok(Took::Done);
        }
        if let Some(id) = file_key(&start) {
            if id == store.keys.current().id() {
                return Ok(Took::Done);
            }
            // without its key there is nothing to read it for
            if store.keys.get(id).next().is_none() {
                self.leave(name());
                return Ok(Took::Done);
            }
        }
        reached(&format!("looked {}", file.path.display()));
        if self.roots.names_database(&held, file.name()) {
            return Ok(Took::Done);
        }
        // a build file keeps its times, which are the build's version (`profiles.build_version`). Every other file
        // gets new ones, so that a copy that skips files by size and time takes it again
        let resealed = stream::reseal_file_in(
            held.handle(),
            file.name(),
            &store.keys,
            store.whole_most,
            file.build,
            &own,
            |swap| {
                reached(&format!("swap {}", file.path.display()));
                store.write(
                    |_| Ok::<_, Failed>(()),
                    |_| {
                        reached("swapping");
                        // a folder moved or replaced meanwhile: looked up again
                        if !file.still_in(&held) {
                            return Err(ResealError::Changed.into());
                        }
                        Ok::<_, Failed>(swap()?)
                    },
                )?;
                Ok::<_, Failed>(())
            },
        );
        let error = match resealed {
            Ok(()) => {
                if self.counted.insert(file.path.clone()) {
                    self.done.files += 1;
                }
                (self.progress)(&self.done);
                return Ok(Took::Done);
            }
            Err(Failed::Store(error)) => return Err(error),
            Err(Failed::File(error)) => error,
        };
        match error {
            ResealError::Changed => Ok(Took::Changed),
            // gone, as with a profile deleted meanwhile
            ResealError::Reading(VaultError::Io(ErrorKind::NotFound)) => Ok(Took::Gone),
            ResealError::Writing(VaultError::Io(ErrorKind::NotFound))
                if held.look(file.name(), false).is_err() =>
            {
                Ok(Took::Gone)
            }
            ResealError::Reading(VaultError::Io(kind)) if !file.watch => {
                Err(VaultError::Io(kind).into())
            }
            ResealError::Writing(error) if !(store.phone && file.watch) => Err(error.into()),
            _ => {
                self.leave(name());
                Ok(Took::Done)
            }
        }
    }
}

/// Whether opening a folder failed as something else is in its place
fn no_folder(error: &io::Error) -> bool {
    error.kind() == ErrorKind::NotADirectory || error.raw_os_error() == Some(libc::ELOOP)
}

/// Whether a file that can't be opened can be looked at, or is gone: else it is its folder that can't be entered
fn in_reach(held: &Held, file: &AppFile) -> bool {
    match held.look(file.name(), false) {
        Ok(_) => true,
        Err(error) => error.kind() == ErrorKind::NotFound,
    }
}

#[cfg(test)]
#[path = "../tests/unit/reseal_beside.rs"]
mod tests;
