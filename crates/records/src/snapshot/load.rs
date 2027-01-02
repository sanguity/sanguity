//! One profile's rows as the store holds them, and its files

use std::cell::RefCell;
use std::collections::HashMap;
use std::fmt;
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read as Bytes};
use std::path::{Path, PathBuf};

use pycompat::date::Date;
use pycompat::json::{self, Int, More, Options, Value};
use pycompat::text::strip;
use pycompat::zone::Zone;
use store::error::StoreError;
use store::files::{self, Folder, MOST_CARD, MOST_PHOTO, MOST_UPLOAD, MOST_WATCH, Name};
use store::rows::ProfileId;
use store::rows::whole::{self, Held};
use store::tx::Read;
use vault::error::VaultError;
use vault::key::Keyring;
use vault::seal::FIELD;
use vault::stream::{self, Opener};

use super::ctx::{Attached, FileError, FileRef, Listing};
use super::key::Key;
use super::records::Map;
use super::rows::{COLUMNS, Columns, Rows, RowsError};

/// The most one load builds, counted as each row and column it holds at its size in memory, and the text of each, JSON
/// as it is read
pub const MOST_BUILT: usize = 1 << 30;

/// What says how long a sealed file is
const HEAD: u64 = 19;

/// The tables only a phone's database has, which its rows layer alone holds
const PHONES: [&str; 2] = ["meta", "sqlite_sequence"];

/// The columns that hold JSON, by table (`tools/recorder/layers/rows.py`)
const JSON: &[(&str, &[&str])] = &[
    ("activity", &["detail"]),
    ("claim_appeals", &["body"]),
    ("connect_pending", &["kinds"]),
    (
        "connections",
        &[
            "secret",
            "report",
            "cursor",
            "pending_cursor",
            "kinds",
            "attach",
        ],
    ),
    ("cost_bills", &["body"]),
    ("cost_marks", &["value"]),
    ("cost_plans", &["body"]),
    ("csv_maps", &["mapping"]),
    ("doc_catalog", &["body"]),
    ("doc_links", &["body"]),
    ("doc_rules", &["body"]),
    ("edits", &["value"]),
    ("events", &["body", "detail", "cost"]),
    ("family_entries", &["body"]),
    ("followups", &["body"]),
    ("import_undos", &["entry"]),
    ("imports", &["meta", "note"]),
    ("insurance_plans", &["body"]),
    (
        "jobs",
        &["warnings", "summary", "keep", "labs", "same", "units"],
    ),
    ("journal", &["body"]),
    ("labmap_changes", &["value"]),
    ("labmaps", &["source"]),
    ("look_marks", &["value"]),
    ("med_doses", &["body"]),
    ("med_entries", &["body"]),
    ("med_reminders", &["body"]),
    ("med_supply", &["body"]),
    ("records_requests", &["body"]),
    ("results", &["body"]),
    ("same_results", &["value"]),
    ("series", &["body"]),
    ("settings", &["value", "sealed"]),
    ("share_links", &["scope"]),
    ("sync_changes", &["previous"]),
    ("sync_removed", &["row"]),
    ("sync_skipped", &["detail"]),
    ("unit_choices", &["value"]),
    ("uploads", &["manifest"]),
    ("visit_prep_items", &["body"]),
    ("visit_preps", &["body"]),
];

/// The one JSON value that holds sealed values of its own: an events row set aside whole, as stored
const NESTED: (&str, &str) = ("sync_removed", "row");

/// The key of a profile's cycle tracking setting, and the marks that say which deletions are still owed
const CYCLE: &str = "_cycle";
const OWED: &str = "cycle_owed";
const RESTORED: &str = "cycle_restored";

/// Why a profile's rows weren't loaded. It names a table and a column at most
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LoadError {
    Store(StoreError),
    Rows(RowsError),
    /// The profile's rows come to more than a load builds
    TooLarge,
}

impl From<StoreError> for LoadError {
    fn from(error: StoreError) -> LoadError {
        LoadError::Store(error)
    }
}

impl From<RowsError> for LoadError {
    fn from(error: RowsError) -> LoadError {
        LoadError::Rows(error)
    }
}

impl fmt::Display for LoadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LoadError::Store(error) => error.fmt(f),
            LoadError::Rows(error) => error.fmt(f),
            LoadError::TooLarge => f.write_str("the profile's rows are too large to load"),
        }
    }
}

impl std::error::Error for LoadError {}

/// Where an emptied cell is a record or a correction that can't be read, and not one that says nothing
const EMPTIED: [(&str, &str); 3] = [("events", "body"), ("events", "detail"), ("edits", "value")];

/// What a load may still build
struct Room {
    left: usize,
    /// More was asked for than there was
    over: bool,
}

impl Room {
    fn take(&mut self, bytes: usize) -> bool {
        match self.left.checked_sub(bytes) {
            Some(left) if !self.over => self.left = left,
            _ => self.over = true,
        }
        !self.over
    }
}

/// What a value read from JSON points to: each item and entry at its size, and its texts
fn size_of_read(value: &Value) -> usize {
    let mut total = 0_usize;
    let mut open = vec![value];
    while let Some(value) = open.pop() {
        let more = match value {
            Value::Str(text) => text.len(),
            Value::Int(Int::Big(text)) | Value::Decimal(_, text) => text.len(),
            Value::Array(items) => {
                open.extend(items);
                items.len().saturating_mul(size_of::<Value>())
            }
            Value::Object(map) => {
                let texts = map.iter().map(|(key, item)| {
                    open.push(item);
                    key.as_str().len()
                });
                let texts: usize = texts.sum();
                let entry = size_of::<json::Key>() + size_of::<Value>();
                texts.saturating_add(map.len().saturating_mul(entry))
            }
            Value::Null | Value::Bool(_) | Value::Int(Int::Small(_)) | Value::Float(_) => 0,
        };
        total = total.saturating_add(more);
    }
    total
}

/// A JSON text as it is read; None where it is none, or takes more than there is room for. The read stops as soon as it
/// takes more than is left, and what it made is counted. `mended` is set where a lone surrogate became U+FFFD
fn parsed(text: &str, room: &mut Room, mended: &mut bool) -> Option<Value> {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    let (mut left, mut over) = (room.left, false);
    let mut charge = |bytes| {
        match left.checked_sub(bytes) {
            Some(rest) => left = rest,
            None => over = true,
        }
        !over
    };
    let more = More {
        charge: Some(&mut charge),
        ..More::default()
    };
    let read = json::read_with(text, &options, more);
    room.over |= over;
    let read = read.ok()?; // weakened: the caller counts it, or asks `room`
    *mended |= read.mended;
    room.take(size_of_read(&read.value));
    Some(read.value)
}

/// `value` with each sealed text in it opened and read; None where one doesn't open or read
fn opened(value: Value, ring: &Keyring, room: &mut Room, mended: &mut bool) -> Option<Value> {
    Some(match value {
        Value::Str(text) if text.starts_with(FIELD) => {
            let inner = vault::seal::open_field(ring, &text).ok()?; // weakened: counted by the caller
            let inner = parsed(&inner, room, mended)?;
            opened(inner, ring, room, mended)?
        }
        Value::Array(items) => {
            let items = items
                .into_iter()
                .map(|item| opened(item, ring, room, mended));
            Value::Array(items.collect::<Option<_>>()?)
        }
        Value::Object(map) => {
            let mut out = Map::default();
            for (key, item) in map.into_iter() {
                out.insert(key.as_str().to_owned(), opened(item, ring, room, mended)?);
            }
            Value::Object(out)
        }
        other => other,
    })
}

/// A column's value as the rows take it, and whether it is one to count that the rows would not: a JSON column takes any
/// kind, so one that can't be read is counted here and is `null`, and one that was mended is counted and kept. Any
/// other column that can't be read is given a kind it doesn't hold, and its row's mark says what becomes of it
fn cell(
    held: Held,
    json: bool,
    nested: bool,
    ring: &Keyring,
    room: &mut Room,
) -> (Option<Value>, bool) {
    let unread = || match json {
        true => (Some(Value::Null), true),
        false => (Some(Value::Bool(false)), false),
    };
    let mut mended = false;
    let value = match held {
        Held::Null => return (None, false),
        Held::Unread => return unread(),
        Held::Int(n) => Value::Int(Int::Small(n)),
        Held::Real(x) => Value::Float(x),
        Held::Text(text) if !json => {
            room.take(text.len());
            Value::Str(text)
        }
        Held::Text(text) if text.is_empty() => return (None, false),
        Held::Text(text) => {
            let value = parsed(&text, room, &mut mended);
            let value = match value {
                Some(value) if nested => opened(value, ring, room, &mut mended),
                value => value,
            };
            match value {
                Some(value) => value,
                None => return unread(),
            }
        }
    };
    (Some(value), mended)
}

/// Reads one table's rows of the profile into `rows`
fn table(
    rows: &mut Rows,
    read: &Read<'_>,
    ring: &Keyring,
    profile: ProfileId,
    (table, columns): (&'static str, &[&'static str]),
    room: &mut Room,
) -> Result<(), LoadError> {
    let json = JSON.iter().find(|(name, _)| *name == table);
    let json: &[&str] = json.map_or(&[], |(_, columns)| columns);
    let mut out: Vec<Columns> = Vec::new();
    let mut odd = Vec::new();
    // a row's own size, and that of each column as it is gathered
    let size = Rows::size_of_a_row(table) + columns.len() * size_of::<(Box<str>, Option<Value>)>();
    whole::of_profile(read, ring, profile, table, |names, held| {
        // the rows that follow one there was no room for are read and dropped
        if !room.take(size) {
            return;
        }
        let mut row = Columns::with_capacity(columns.len());
        for (name, held) in names.iter().zip(held) {
            // a column the rows have no field for is left where it is
            let Some(&column) = columns.iter().find(|&&column| column == name) else {
                continue;
            };
            let nested = (table, column) == NESTED;
            let emptied = matches!(&held, Held::Text(text) if text.is_empty())
                && EMPTIED.contains(&(table, column));
            let (value, count) = match emptied {
                true => (Some(Value::Null), true),
                false => cell(held, json.contains(&column), nested, ring, room),
            };
            // a stored record that opens but is no object says nothing of itself: counted with those that don't open
            let no_record = (table, column) == ("events", "body")
                && matches!(&value, Some(value) if !matches!(value, Value::Object(_)));
            if count || no_record {
                odd.push(column);
            }
            row.push((column.into(), value));
        }
        out.push(row);
    })?;
    if room.over {
        return Err(LoadError::TooLarge);
    }
    rows.table(table, out)?;
    for column in odd {
        rows.unread.add(table, column);
    }
    Ok(())
}

/// A whole number as 0.4.2's `int()` takes it from a mark
fn number(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Str(text) => strip(text).parse().ok(), // weakened: a text that is no number makes the mark unreadable
        _ => None,
    }
}

/// The profiles a mark names: `cycle_owed`, a list of them or each with the highest ids its deletion covers (or `null`);
/// `cycle_restored`, a list. None where the mark isn't one
fn marked(text: &str, limits: bool, room: &mut Room) -> Option<Vec<i64>> {
    match parsed(text, room, &mut false)? {
        Value::Array(items) => items.iter().map(number).collect(),
        Value::Object(map) => {
            let covers = |held: &Value| match held {
                Value::Null => true,
                Value::Array(ids) => ids.iter().all(|id| number(id).is_some()),
                _ => false,
            };
            let named = map.iter().map(|(key, held)| {
                let fits = !limits || covers(held);
                let id = strip(key.as_str()).parse().ok(); // weakened: as above
                id.filter(|_| fits)
            });
            named.collect()
        }
        _ => None,
    }
}

/// Whether the app still owes the profile a deletion of cycle records (`cycle_tracking.owed`). While a mark that says so
/// can't be read, a profile whose setting asks for its records to be deleted, or can't be read itself, is owed one
fn cycle_owed(
    rows: &Rows,
    read: &Read<'_>,
    profile: i64,
    room: &mut Room,
) -> Result<bool, LoadError> {
    let mut unread = false;
    for (name, limits) in [(OWED, true), (RESTORED, false)] {
        // a mark that holds nothing is as none
        let named = match read.meta(name) {
            Ok(stored) if stored.as_deref().is_none_or(str::is_empty) => continue,
            Ok(_) => match read.meta_sealed(name) {
                Ok(text) => text.and_then(|text| marked(&text, limits, room)),
                Err(StoreError::Vault(_)) => None,
                Err(error) => return Err(error.into()),
            },
            Err(StoreError::Body { .. }) => None,
            Err(error) => return Err(error.into()),
        };
        if room.over {
            return Err(LoadError::TooLarge);
        }
        match named {
            Some(named) if named.contains(&profile) => return Ok(true),
            Some(_) => {}
            None => unread = true,
        }
    }
    let setting = rows
        .settings
        .iter()
        .find(|row| &*row.key == CYCLE && (row.profile_id, row.user_id) == (Some(profile), None));
    Ok(unread
        && setting.is_some_and(|row| match &row.sealed {
            Some(Value::Object(held)) => held.get("purge").is_some_and(truthy),
            _ => true,
        }))
}

/// Python's truth of a value
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(yes) => *yes,
        Value::Int(Int::Small(n)) => *n != 0,
        Value::Int(_) => true,
        // none is read: `keep_decimals` is off
        Value::Decimal(..) => true,
        Value::Float(x) => *x != 0.0,
        Value::Str(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// The profile's rows and what says which they are, all read in `read`'s one transaction; None where there is no such
/// profile. `today` and its `zone` are the caller's.
///
/// A value that can't be read is counted in [`Rows::unread`] and the rest comes. The load fails only where such a value
/// is in a row that hides, ends or takes back something, or is the profile's own, or where the rows come to more than
/// [`MOST_BUILT`].
pub fn load(
    read: &Read<'_>,
    ring: &Keyring,
    profile: i64,
    today: Date,
    zone: &Zone,
) -> Result<Option<(Key, Rows)>, LoadError> {
    load_within(read, ring, profile, today, zone, MOST_BUILT)
}

/// What says which records of the profile `read`'s moment has, without reading them; None where there is no such
/// profile
pub fn key(
    read: &Read<'_>,
    ring: &Keyring,
    profile: i64,
    today: Date,
    zone: &Zone,
) -> Result<Option<Key>, LoadError> {
    let mut room = Room {
        left: MOST_BUILT,
        over: false,
    };
    own_row(
        &mut Rows::default(),
        read,
        ring,
        profile,
        (today, zone),
        &mut room,
    )
}

/// Reads the profile's own row into `rows`, which says whether there is such a profile, and which records these are
fn own_row(
    rows: &mut Rows,
    read: &Read<'_>,
    ring: &Keyring,
    profile: i64,
    (today, zone): (Date, &Zone),
    room: &mut Room,
) -> Result<Option<Key>, LoadError> {
    for &(name, columns) in COLUMNS.iter().filter(|(name, _)| *name == "profiles") {
        table(rows, read, ring, ProfileId(profile), (name, columns), room)?;
    }
    // whatever can't be read of it, its own row first: one left out for that is not a profile that isn't there
    if let Some((table, column, _)) = rows.unread.iter().next() {
        return Err(StoreError::Body { table, column }.into());
    }
    Ok(rows.profiles.first().map(|row| Key {
        profile,
        rev: row.records_rev,
        created: row.created,
        today,
        zone: zone.name().into(),
    }))
}

/// [`load`], building no more than `most`
pub fn load_within(
    read: &Read<'_>,
    ring: &Keyring,
    profile: i64,
    today: Date,
    zone: &Zone,
    most: usize,
) -> Result<Option<(Key, Rows)>, LoadError> {
    let mut room = Room {
        left: most,
        over: false,
    };
    let mut rows = Rows::default();
    let of = ProfileId(profile);
    let Some(key) = own_row(&mut rows, read, ring, profile, (today, zone), &mut room)? else {
        return Ok(None);
    };
    for &(name, columns) in COLUMNS {
        if name != "profiles" && !PHONES.contains(&name) {
            table(&mut rows, read, ring, of, (name, columns), &mut room)?;
        }
    }
    rows.cycle_owed = cycle_owed(&rows, read, profile, &mut room)?;
    Ok(Some((key, rows)))
}

/// The profile's rows of `tables` alone, read as [`load`] reads them and building no more than `most`. `Constraint`
/// for a name that is no table's; `Body` where "profiles" is asked for and the profile's own row can't be read
pub fn part(
    read: &Read<'_>,
    ring: &Keyring,
    profile: i64,
    tables: &[&str],
    most: usize,
) -> Result<Rows, LoadError> {
    let mut room = Room {
        left: most,
        over: false,
    };
    let mut rows = Rows::default();
    let known = |table: &&str| COLUMNS.iter().any(|(name, _)| name == table);
    if !tables.iter().all(known) {
        return Err(StoreError::Constraint.into());
    }
    for &(name, columns) in COLUMNS.iter().filter(|(name, _)| tables.contains(name)) {
        table(
            &mut rows,
            read,
            ring,
            ProfileId(profile),
            (name, columns),
            &mut room,
        )?;
    }
    let own = rows.unread.iter().find(|(table, ..)| *table == "profiles");
    if let Some((table, column, _)) = own {
        return Err(StoreError::Body { table, column }.into());
    }
    Ok(rows)
}

/// A profile's files in the data folder, those its rows name in the folders outside, and what a receiver wrote
pub struct Files<'a> {
    folder: Folder,
    ring: &'a Keyring,
    profile: i64,
    outside: Vec<PathBuf>,
    summary: Option<PathBuf>,
    real: Real,
}

/// The real path of each folder asked for, worked out once: a list of a thousand documents asks for the same few
#[derive(Default)]
struct Real(RefCell<HashMap<PathBuf, PathBuf>>);

impl Real {
    /// One that isn't there is asked for again: it may be made meanwhile
    fn folder(&self, folder: &Path) -> io::Result<PathBuf> {
        if let Some(real) = self.0.borrow().get(folder) {
            return Ok(real.clone());
        }
        let real = fs::canonicalize(folder)?;
        self.0.borrow_mut().insert(folder.to_owned(), real.clone());
        Ok(real)
    }

    /// A file's own, by its folder's; whatever it leads to where it is a link itself
    fn file(&self, path: &Path) -> io::Result<PathBuf> {
        match (path.parent(), path.file_name()) {
            (Some(folder), Some(name)) if !fs::symlink_metadata(path)?.is_symlink() => {
                Ok(self.folder(folder)?.join(name))
            }
            _ => fs::canonicalize(path),
        }
    }
}

impl fmt::Debug for Files<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Files")
    }
}

impl<'a> Files<'a> {
    /// `outside`: the folders, besides the profile's own, that a path a row holds may lead into (the records folder,
    /// the build folder, an older install's `www/`). The receiver's folder is none of them: it holds every profile's
    pub fn new(folder: Folder, ring: &'a Keyring, profile: i64, outside: Vec<PathBuf>) -> Self {
        Files {
            folder,
            ring,
            profile,
            outside,
            summary: None,
            real: Real::default(),
        }
    }

    /// This profile's own summary file, which the receiver writes. It, `cycle.json` beside it and the recordings in
    /// `ecg/` beside it are read for the watch's, cycle and ECG references, and for no other
    pub fn watch(mut self, summary: PathBuf) -> Self {
        self.summary = Some(summary);
        self
    }

    /// Where the receiver writes this profile's cycle records
    fn received(&self) -> Option<PathBuf> {
        Some(self.summary.as_ref()?.parent()?.join("cycle.json"))
    }
}

/// A name that is one file's and no path
fn plain(name: &str) -> Result<Name, FileError> {
    Name::parse(name).ok_or(FileError::Unreadable)
}

/// A file's name, or a path below a folder, that a record's own files may have: no part of it leads up or out
fn below(part: &str) -> Result<&str, FileError> {
    let good = part
        .split('/')
        .all(|name| !matches!(name, "" | "." | "..") && !name.contains('\\'));
    good.then_some(part).ok_or(FileError::Unreadable)
}

fn failed(error: io::Error) -> FileError {
    match error.kind() {
        ErrorKind::NotFound => FileError::Missing,
        _ => FileError::Unreadable,
    }
}

impl Files<'_> {
    fn own(&self) -> PathBuf {
        self.folder.profile(self.profile)
    }

    /// Where a file lies, by what its row holds
    fn path(&self, file: &FileRef) -> Result<PathBuf, FileError> {
        let watch = |name: &str| self.own().join("watch").join(name);
        let held = |path: &str| {
            let path = PathBuf::from(path);
            path.is_absolute()
                .then_some(path)
                .ok_or(FileError::Unreadable)
        };
        Ok(match file {
            FileRef::Document { path, part: None } => held(path)?,
            FileRef::Document {
                path,
                part: Some(part),
            } => {
                let path = held(path)?;
                let folder = path.parent().ok_or(FileError::Unreadable)?;
                folder.join(below(part)?)
            }
            FileRef::InsurancePhoto { file } => self.folder.card(self.profile, &plain(file)?),
            FileRef::JournalPhoto { file } => self.folder.photo(self.profile, &plain(file)?),
            FileRef::WatchFile { path } => held(path)?,
            FileRef::WatchOwn => watch("daily.json"),
            FileRef::WatchSide => watch("apple-health.json"),
            FileRef::WatchImport { import } => self.folder.watch(self.profile, *import),
            FileRef::Ecg { name, watch_file } => {
                let name = format!("{}.json.gz", plain(name)?.as_str());
                let beside = watch_file
                    .as_deref()
                    .and_then(|path| Path::new(path).parent())
                    .map(|folder| folder.join("ecg").join(&name));
                match beside.filter(|path| path.is_file()) {
                    Some(path) => path,
                    None => watch("ecg").join(name),
                }
            }
            FileRef::CycleReceived => self.received().ok_or(FileError::Missing)?,
            FileRef::CycleImport { import } => watch("cycle").join(format!("{import}.json")),
            FileRef::Upload { upload, file } => {
                self.folder.upload(self.profile, *upload, &plain(file)?)
            }
        })
    }

    /// Whether `real` is what the receiver wrote for this profile, asked for as that
    fn of_the_receiver(&self, file: &FileRef, real: &Path) -> bool {
        let is = |path: Option<PathBuf>| {
            path.is_some_and(|path| fs::canonicalize(path).is_ok_and(|path| path == real))
        };
        match file {
            FileRef::WatchFile { .. } => is(self.summary.clone()),
            FileRef::CycleReceived => is(self.received()),
            FileRef::Ecg { .. } => {
                let folder = self.summary.as_deref().and_then(Path::parent);
                let ecg = folder.and_then(|of| fs::canonicalize(of.join("ecg")).ok()); // weakened: no folder, so no file in it
                ecg.is_some_and(|ecg| real.parent() == Some(&*ecg))
            }
            _ => false,
        }
    }

    /// The file itself, whatever leads to it, where it is one of this profile's to read: in its own folder, in one of
    /// the folders outside and in no profile's, or the receiver's for it. With whether it is in its own, where
    /// everything is sealed
    fn found(&self, file: &FileRef) -> Result<(PathBuf, bool), FileError> {
        let real = self.real.file(&self.path(file)?).map_err(failed)?;
        let within =
            |folder: &Path| (self.real.folder(folder)).is_ok_and(|folder| real.starts_with(folder));
        let own = within(&self.own());
        let profiles = within(&self.folder.data().join("profiles"));
        let allowed = own
            || !profiles && self.outside.iter().any(|folder| within(folder))
            || self.of_the_receiver(file, &real);
        if !allowed || !real.is_file() {
            return Err(FileError::Unreadable);
        }
        Ok((real, own))
    }
}

/// A sealed file's plain bytes, a piece at a time
struct Pieces {
    from: Opener<Box<dyn Bytes + Send>>,
    piece: io::Cursor<Vec<u8>>,
}

impl Bytes for Pieces {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        loop {
            let read = self.piece.read(into)?;
            if read > 0 || into.is_empty() {
                return Ok(read);
            }
            match self.from.next_chunk() {
                Ok(Some(piece)) => {
                    let held = self.piece.get_mut();
                    held.clear();
                    held.extend_from_slice(piece);
                    self.piece.set_position(0);
                }
                Ok(None) => return Ok(0),
                Err(error) => return Err(io::Error::new(ErrorKind::InvalidData, error)),
            }
        }
    }
}

impl Attached for Files<'_> {
    fn open(&self, file: &FileRef) -> Result<Box<dyn Bytes + '_>, FileError> {
        let (path, own) = self.found(file)?;
        let most = match file {
            FileRef::Document { .. } | FileRef::Upload { .. } => MOST_UPLOAD,
            FileRef::InsurancePhoto { .. } => MOST_CARD,
            FileRef::JournalPhoto { .. } => MOST_PHOTO,
            _ => MOST_WATCH,
        };
        match stream::open_file(&path, self.ring, most) {
            Ok(from) => Ok(Box::new(Pieces {
                from,
                piece: io::Cursor::default(),
            })),
            // what a person's own export holds, or a receiver wrote before files were sealed
            Err(VaultError::NotSealed) if !own => Ok(Box::new(File::open(path).map_err(failed)?)),
            // one sealed whole and longer than is opened piece by piece
            Err(VaultError::TooLarge) => {
                let whole = files::open_sealed(&path, self.ring, most);
                let whole = whole.map_err(|_| FileError::Unreadable)?;
                Ok(Box::new(io::Cursor::new(whole)))
            }
            Err(_) => Err(FileError::Unreadable),
        }
    }

    fn exists(&self, file: &FileRef) -> bool {
        self.found(file).is_ok()
    }

    fn list(&self, folder: Listing) -> Result<Vec<Box<str>>, FileError> {
        let folder = self.own().join(match folder {
            Listing::WatchImports => "watch/imports",
            Listing::CycleImports => "watch/cycle",
        });
        let entries = match fs::read_dir(folder) {
            Ok(entries) => entries,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Vec::new()),
            Err(_) => return Err(FileError::Unreadable),
        };
        let mut out = Vec::new();
        for entry in entries {
            let entry = entry.map_err(failed)?;
            if entry.path().is_file()
                && let Some(name) = entry.file_name().to_str()
            {
                out.push(name.into());
            }
        }
        Ok(out)
    }

    fn same(&self, a: &FileRef, b: &FileRef) -> bool {
        matches!((self.path(a), self.path(b)), (Ok(a), Ok(b)) if a == b)
    }

    /// By its length and its first bytes
    fn size(&self, file: &FileRef) -> Option<u64> {
        let (path, _) = self.found(file).ok()?;
        let file = File::open(path).ok()?;
        let length = file.metadata().ok()?.len();
        let mut head = Vec::new();
        file.take(HEAD).read_to_end(&mut head).ok()?;
        stream::plain_size(length, &head).ok()
    }
}
