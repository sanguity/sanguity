//! The `archive`, `manifest`, `under_way` and `row_bodies` targets: damaged input to the data store. Each panics where
//! something outside the folder it was given changes, or where what was read does not survive being written again, and
//! says whether anything was read. No message here holds any of the input.
//! `store/tests/fuzz_store.rs` takes this file in too.

use std::cell::Cell;
use std::fs::{self, File};
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, OnceLock, PoisonError};

use flate2::Compression;
use flate2::write::GzEncoder;
use pycompat::json::{self, Int, Object, Value};
use sha2::{Digest, Sha256};
use store::backup::Now;
use store::backup::check::check;
use store::backup::manifest::manifest_digest;
use store::backup::read::{Limits, verify};
use store::error::StoreError;
use store::files::Folder;
use store::gate;
use store::lock;
use store::open::{Options, Store};
use store::raw::{self, Column, Stored};
use store::restore::journal::{Unfinished, put_back, tidy, unfinished};
use store::restore::swap::{How, prepare};
use store::rows::ProfileId;
use store::rows::install::outside_contacts;
use store::rows::people::profiles;
use store::rows::records::{events, imports, labmaps};
use store::schema::{VERSION, Version};
use store::sealed::{Kept, Unread};
use vault::key::Keyring;
use vault::seal::seal_field;

/// A made-up key, the store's tests' own
const KEY: &[u8] = include_bytes!("../../store/tests/data/recorded/key");
const NOW: Now = Now {
    at: 1_794_744_000,
    offset: 0,
};
/// What lies beside every folder a target works in, and is never to change
const OUTSIDE: &str = "outside";

thread_local! {
    static SWAPPED: Cell<u64> = const { Cell::new(0) };
    static LAID: Cell<(u64, u64)> = const { Cell::new((0, 0)) };
}

/// How many inputs this thread's `manifest` runs have laid over a good manifest, and how many of those were swapped in
pub fn laid() -> (u64, u64) {
    LAID.get()
}

/// How many backups this thread's `archive` or `manifest` runs have swapped in with a profile's file in them
pub fn swapped() -> u64 {
    SWAPPED.get()
}

/// Removes what `row_bodies` keeps from one input to the next
pub fn done() {
    ROWS.lock().unwrap_or_else(PoisonError::into_inner).take();
}

/// What `row_bodies` keeps from one input to the next
static ROWS: Mutex<Option<Rows>> = Mutex::new(None);

// each target's binary takes this file in whole and calls one function of it
const _: () = {
    let _ = (archive, manifest, under_way, row_bodies); // weakened: only names them, nothing is run
    let _ = (swapped, laid, done); // weakened: as above
};

fn keys() -> Option<Keyring> {
    Keyring::parse(KEY).ok()
}

/// A folder of one input's own, removed with everything in it as this is dropped
struct Scratch(PathBuf);

impl Scratch {
    fn new() -> Option<Self> {
        static MADE: AtomicU64 = AtomicU64::new(0);
        let number = MADE.fetch_add(1, Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!("fuzz-store-{}-{number}", std::process::id()));
        // its own: one that is there already is somebody else's
        fs::create_dir(&path).ok()?;
        fs::write(path.join(OUTSIDE), OUTSIDE).ok()?;
        Some(Self(path))
    }

    fn folder(&self, name: &str) -> Option<PathBuf> {
        let path = self.0.join(name);
        fs::create_dir_all(&path).ok()?;
        Some(path)
    }

    fn untouched(&self) {
        let outside = fs::read(self.0.join(OUTSIDE)).unwrap_or_default();
        assert!(outside == OUTSIDE.as_bytes(), "a file outside changed");
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        // what can't be removed is left for whoever empties the temporary folder
        fs::remove_dir_all(&self.0).ok(); // weakened: clearing up is no part of what is tried
    }
}

/// Bytes taken from the front of an input, 0 where there are none left
struct Input<'a>(&'a [u8]);

impl<'a> Input<'a> {
    fn byte(&mut self) -> u8 {
        let Some((&first, rest)) = self.0.split_first() else {
            return 0;
        };
        self.0 = rest;
        first
    }

    fn take(&mut self, most: usize) -> &'a [u8] {
        let (taken, rest) = self.0.split_at_checked(most).unwrap_or((self.0, &[]));
        self.0 = rest;
        taken
    }
}

/// The database of a new install with profile 1, whose folder a backup may then hold, made once
fn database() -> Option<&'static [u8]> {
    static MADE: OnceLock<Option<Vec<u8>>> = OnceLock::new();
    MADE.get_or_init(|| {
        let scratch = Scratch::new()?;
        let data = scratch.folder("data")?;
        let store = opened(&data)?;
        store
            .write(
                |_| Ok::<_, StoreError>(()),
                |write| {
                    profiles::insert(
                        write,
                        &profiles::New {
                            name: "a",
                            created: 0,
                            linked_build: 0,
                            build_mtime: None,
                            watch_file: None,
                            records_rev: 0,
                            settings_seeded: 0,
                            uid: None,
                        },
                    )
                },
            )
            .ok()?;
        drop(store);
        fs::read(data.join("sanguity.db")).ok()
    })
    .as_deref()
}

fn opened(data: &Path) -> Option<Store> {
    let passed = gate::enter(data, Some(&keys()?)).ok()?;
    Store::open(passed, keys()?, Options::server(NOW.at, Version::FIRST)).ok()
}

/// Small enough that no input makes a run slow or large
fn limits() -> Limits {
    Limits {
        members: 32,
        unpacked: 4 << 20,
        member: 2 << 20,
        manifest: 64 << 10,
        names: 16 << 10,
        values: 2000,
        watch_db: 1 << 20,
        ..Limits::server()
    }
}

/// A member of a tar: its name, its kind and its bytes
type Member = (Vec<u8>, u8, Vec<u8>);

/// A gzipped tar of the members: each name as it is given, whatever it is, with a tar's own kind of member
fn archive_of(members: &[Member]) -> Option<Vec<u8>> {
    let mut to = tar::Builder::new(GzEncoder::new(Vec::new(), Compression::fast()));
    for (name, kind, bytes) in members {
        let mut header = tar::Header::new_ustar();
        let field = &mut header.as_old_mut().name;
        for (to, from) in field.iter_mut().zip(name) {
            *to = *from;
        }
        header.set_entry_type(tar::EntryType::new(*kind));
        header.set_mode(0o600);
        header.set_size(bytes.len() as u64);
        header.set_cksum();
        to.append(&header, bytes.as_slice()).ok()?;
    }
    to.into_inner().ok()?.finish().ok()
}

fn hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// A manifest of `files`, with the members of `over` in place of its own, sealed
fn manifest_of(files: &[(&str, &[u8])], over: Option<&Value>) -> Option<Vec<u8>> {
    let mut listed = Object::new();
    for (name, bytes) in files {
        listed.insert((*name).to_owned(), Value::Str(hex(bytes)));
    }
    let mut manifest = Object::new();
    manifest.insert("format", Value::Int(Int::Small(1)));
    manifest.insert("schema", Value::Int(Int::Small(VERSION)));
    manifest.insert("created", Value::Str("2026-11-15 12:00:00".to_owned()));
    manifest.insert("files", Value::Object(listed));
    if let Some(Value::Object(over)) = over {
        for (name, value) in over.iter() {
            manifest.insert(name.as_str().to_owned(), value.clone());
        }
    }
    let digest = manifest_digest(&Value::Object(manifest.clone()));
    let seal = seal_field(keys()?.current(), &digest).ok()?;
    manifest.insert("seal", Value::Str(seal));
    let style = json::Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    Some(json::write(&Value::Object(manifest), style).into_bytes())
}

/// The backup at `archive` read, checked, and restored into an empty folder: as far as swapping it in where `whole`.
/// Says whether it passed the first reading
fn restored(scratch: &Scratch, archive: &[u8], whole: bool) -> Option<bool> {
    let path = scratch.0.join("backup.tar.gz");
    fs::write(&path, archive).ok()?;
    let data = scratch.folder("data")?;
    let ring = keys()?;
    let Ok(backup) = verify(&path, &ring, &limits()) else {
        return Some(false);
    };
    check(&backup, &Folder::new(&data));
    let lock = lock::take(&data).ok()?;
    let folder = Folder::new(&data);
    if let Ok(ready) = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)
        && whole
        && let Ok(swapped) = ready.told().swap()
    {
        // a refusal here is an answer too
        swapped.finish(|_, _| Ok(())).ok(); // weakened: a refusal is an answer, a panic is the find
        if data.join("profiles/1/a").is_file() {
            SWAPPED.set(SWAPPED.get() + 1);
        }
    }
    Some(true)
}

/// A file as a backup: the input itself, or members made of its pieces, or a database of ours with bytes changed
pub fn archive(data: &[u8]) -> bool {
    let mut input = Input(data);
    let how = input.byte();
    let Some(scratch) = Scratch::new() else {
        return false;
    };
    let bytes = match how % 4 {
        0 => Some(input.0.to_vec()),
        1 | 2 => members(&mut input)
            .and_then(|mut members| {
                // mostly under a seal that lists them all, so that their names and bytes are reached
                if !how.is_multiple_of(8) {
                    listed(&mut members)?;
                }
                archive_of(&members)
            })
            .map(|mut made| {
                // and now and then cut short or changed
                if how % 4 == 2 {
                    let at = usize::from(input.byte()) * 7 % made.len().max(1);
                    if input.byte().is_multiple_of(2) {
                        made.truncate(at);
                    } else if let Some(byte) = made.get_mut(at) {
                        *byte ^= input.byte() | 1;
                    }
                }
                made
            }),
        _ => damaged_database(&mut input),
    };
    let read = bytes.and_then(|bytes| restored(&scratch, &bytes, how >= 0xe0));
    scratch.untouched();
    read == Some(true)
}

/// Names a member may have, and ones it may not
const NAMES: [&str; 12] = [
    "sanguity.db",
    "manifest.json",
    "profiles/1/a",
    "profiles/1",
    "build/data.json",
    "server/server-settings.json",
    "watch/profiles/1/watch.db",
    "../outside",
    "/outside",
    "profiles/../../outside",
    "sanguity.db-wal",
    "restore-under-way.json",
];

fn members(input: &mut Input<'_>) -> Option<Vec<Member>> {
    let mut members = Vec::new();
    for _ in 0..input.byte() % 6 {
        let which = usize::from(input.byte());
        let name = match NAMES.get(which % (NAMES.len() + 1)) {
            Some(name) => name.as_bytes().to_vec(),
            None => {
                let length = usize::from(input.byte() % 60);
                input.take(length).to_vec()
            }
        };
        // mostly a plain file; else a link, a folder, a PAX header, a device
        let kind = *b"0000000012357xgL".get(usize::from(input.byte() % 16))?;
        let bytes = if name == b"sanguity.db" && input.byte() > 64 {
            database()?.to_vec()
        } else {
            let length = usize::from(input.byte());
            input.take(length).to_vec()
        };
        members.push((name, kind, bytes));
    }
    Some(members)
}

/// Adds the database and a profile's file where none is there, and a sealed manifest of the members as they are
fn listed(members: &mut Vec<Member>) -> Option<()> {
    members.retain(|(name, ..)| name != b"manifest.json");
    if members.iter().all(|(name, ..)| name != b"sanguity.db") {
        members.push((b"sanguity.db".to_vec(), b'0', database()?.to_vec()));
    }
    if members
        .iter()
        .all(|(name, ..)| !name.starts_with(b"profiles"))
    {
        members.push((b"profiles/1/a".to_vec(), b'0', b"made up".to_vec()));
    }
    let files: Vec<(&str, &[u8])> = members
        .iter()
        .filter_map(|(name, _, bytes)| Some((std::str::from_utf8(name).ok()?, bytes.as_slice())))
        .collect();
    let manifest = manifest_of(&files, None)?;
    members.push((b"manifest.json".to_vec(), b'0', manifest));
    Some(())
}

/// A backup that is sealed and whole, of a database with some of its bytes changed
fn damaged_database(input: &mut Input<'_>) -> Option<Vec<u8>> {
    let mut database = database()?.to_vec();
    for _ in 0..=input.byte() % 16 {
        let at = usize::from(u16::from_le_bytes([input.byte(), input.byte()]));
        let at = at * 13 % database.len().max(1);
        let with = input.byte();
        if let Some(byte) = database.get_mut(at) {
            *byte ^= with | 1;
        }
    }
    let manifest = manifest_of(&[("sanguity.db", &database)], None)?;
    archive_of(&[
        (b"sanguity.db".to_vec(), b'0', database),
        (b"manifest.json".to_vec(), b'0', manifest),
    ])
}

/// The manifest of a whole backup: the input's JSON laid over a good one and sealed, or the input itself
pub fn manifest(data: &[u8]) -> bool {
    let mut input = Input(data);
    let how = input.byte();
    let Some(database) = database() else {
        return false;
    };
    let file = b"made up".as_slice();
    let files = [("sanguity.db", database), ("profiles/1/a", file)];
    // whether an object with members of its own went over the good manifest
    let mut laid = false;
    let made = if how.is_multiple_of(4) {
        Some(input.0.to_vec())
    } else {
        let options = json::Options {
            max_depth: 32,
            keep_decimals: false,
        };
        let over = std::str::from_utf8(input.0)
            .ok()
            .and_then(|text| json::read(text, &options).ok())
            .map(|read| read.value);
        laid = matches!(&over, Some(Value::Object(over)) if !over.is_empty());
        manifest_of(&files, over.as_ref())
    };
    let (Some(made), Some(scratch)) = (made, Scratch::new()) else {
        return false;
    };
    let members = [
        (b"sanguity.db".to_vec(), b'0', database.to_vec()),
        (b"profiles/1/a".to_vec(), b'0', file.to_vec()),
        (b"manifest.json".to_vec(), b'0', made),
    ];
    let before = swapped();
    let read = archive_of(&members).and_then(|bytes| restored(&scratch, &bytes, how >= 0xe0));
    scratch.untouched();
    if laid {
        let (all, in_place) = LAID.get();
        LAID.set((all + 1, in_place + u64::from(swapped() > before)));
    }
    read == Some(true)
}

/// A restore's note as it is found in a data folder, and everything that reads one
pub fn under_way(data: &[u8]) -> bool {
    let mut input = Input(data);
    let how = input.byte();
    let Some(scratch) = Scratch::new() else {
        return false;
    };
    let read = noted(&scratch, how, input.0).unwrap_or(false);
    scratch.untouched();
    read
}

fn noted(scratch: &Scratch, how: u8, note: &[u8]) -> Option<bool> {
    let data = scratch.folder("data")?;
    let aside = "before-restore-20261115-120000";
    // what a restore can have left, by the first byte's bits
    let left = [
        (1, data.join("sanguity.db")),
        (2, data.join(aside).join("sanguity.db")),
        (4, data.join("profiles/1/a")),
        (8, data.join(aside).join("profiles/1/b")),
        (16, data.join(aside).join(".restoring.db")),
    ];
    for (bit, path) in &left {
        if how & bit != 0 {
            fs::create_dir_all(path.parent()?).ok()?;
            fs::write(path, "made up").ok()?;
        }
    }
    // no restore's, and so never one's to remove
    fs::create_dir_all(data.join("kept")).ok()?;
    fs::write(data.join("kept/a"), "kept").ok()?;
    File::create(data.join("restore-under-way.json"))
        .and_then(|mut file| file.write_all(note))
        .ok()?;
    let folder = Folder::new(&data);
    let said = unfinished(&folder);
    gate::look(&data, keys().as_ref()).ok(); // weakened: a refusal is an answer, a panic is the find
    if how & 32 != 0
        && let Ok(passed) = gate::enter(&data, keys().as_ref())
    {
        tidy(&passed, None).ok(); // weakened: a refusal is an answer, a panic is the find
    }
    let lock = lock::take(&data).ok()?;
    put_back(&lock, &folder).ok(); // weakened: a refusal is an answer, a panic is the find
    assert!(
        fs::read(data.join("kept/a")).is_ok_and(|kept| kept == b"kept"),
        "a file no restore names changed"
    );
    Some(!matches!(said, Unfinished::Unreadable))
}

/// The number of each row that is written into
const ONE: i64 = 1;

/// A store with one row of each kind that is written into
struct Rows {
    store: Store,
    _scratch: Scratch,
}

impl Rows {
    fn new() -> Option<Self> {
        let scratch = Scratch::new()?;
        let data = scratch.folder("data")?;
        let store = opened(&data)?;
        raw::rows(&store).ok()?;
        Some(Self {
            store,
            _scratch: scratch,
        })
    }

    /// `value` put into the column as another program could, then read, opened, and written again where it opens
    fn tried(&self, which: u8, value: Stored<'_>) -> Option<bool> {
        let column = match which % 5 {
            0 => Column::EventBody,
            1 => Column::EventDetail,
            2 => Column::ImportName,
            3 => Column::LabmapSource,
            _ => Column::ContactHost,
        };
        raw::put(&self.store, column, value).ok()?;
        let profile = ProfileId(1);
        let text = |value: &Value| {
            let style = json::Style {
                ascii: true,
                sort_keys: false,
                compact: true,
            };
            json::write(value, style)
        };
        // the value opened, as text
        let read = || -> Result<Option<String>, StoreError> {
            self.store.read(|read| {
                let opened: Option<Result<String, Unread>> = match which % 5 {
                    0 => events::get(read, profile, ONE)?
                        .map(|row| read.open(&row.body).map(|body| text(&body.0))),
                    1 => events::get(read, profile, ONE)?
                        .and_then(|row| row.detail)
                        .map(|detail| read.open(&detail).map(|body| text(&body.0))),
                    2 => imports::get(read, profile, ONE)?
                        .and_then(|row| row.name)
                        .map(|name| read.open(&name)),
                    3 => labmaps::get(read, Some(profile), ONE)?
                        .map(|row| read.open(&row.source).map(|source| text(&source.0))),
                    _ => outside_contacts::get(read, Some(profile), ONE)?
                        .map(|row| read.open(&row.host)),
                };
                Ok(opened.and_then(Result::ok))
            })
        };
        let Ok(Some(first)) = read() else {
            return Some(false);
        };
        let options = json::Options {
            max_depth: 512,
            keep_decimals: false,
        };
        let parsed = || {
            json::read(&first, &options)
                .ok()
                .map(|read| Kept(read.value))
        };
        let wrote = self.store.write(
            |_| Ok::<_, StoreError>(()),
            |write| {
                match which % 5 {
                    0 => {
                        let body = parsed().ok_or(StoreError::Constraint)?;
                        let change = [events::Change::Body(&body)];
                        events::update(write, profile, ONE, &change)?;
                    }
                    1 => {
                        let body = parsed().ok_or(StoreError::Constraint)?;
                        let change = [events::Change::Detail(Some(&body))];
                        events::update(write, profile, ONE, &change)?;
                    }
                    2 => {
                        let change = [imports::Change::Name(Some(&first))];
                        imports::update(write, profile, ONE, &change)?;
                    }
                    3 => {
                        let source = parsed().ok_or(StoreError::Constraint)?;
                        let source = store::sealed::KeptSpaced(source.0);
                        let change = [labmaps::Change::Source(&source)];
                        labmaps::update(write, Some(profile), ONE, &change)?;
                    }
                    _ => {
                        let change = [outside_contacts::Change::Host(&first)];
                        outside_contacts::update(write, Some(profile), ONE, &change)?;
                    }
                }
                Ok::<_, StoreError>(())
            },
        );
        assert!(
            wrote.is_ok(),
            "a value that opens could not be written again"
        );
        let again = read();
        assert!(
            again.is_ok_and(|again| again.as_deref() == Some(first.as_str())),
            "a value changed on being written again"
        );
        Some(true)
    }
}

/// What a sealed column can hold: the input as it is (text or bytes), the input sealed, or a sealed one with a byte changed
pub fn row_bodies(data: &[u8]) -> bool {
    let mut input = Input(data);
    let how = input.byte();
    let which = input.byte();
    let text = match how % 4 {
        0 => String::from_utf8_lossy(input.0).into_owned(),
        // bytes, not text
        1 => String::new(),
        _ => {
            let changed = how % 4 == 3;
            let (at, with) = if changed {
                (usize::from(input.byte()), input.byte())
            } else {
                (0, 0)
            };
            let plain = String::from_utf8_lossy(input.0);
            let Some(sealed) = keys().and_then(|ring| seal_field(ring.current(), &plain).ok())
            else {
                return false;
            };
            let mut sealed = sealed.into_bytes();
            if changed {
                let at = at % sealed.len().max(1);
                if let Some(byte) = sealed.get_mut(at) {
                    *byte ^= with | 1;
                }
            }
            String::from_utf8_lossy(&sealed).into_owned()
        }
    };
    let value = match how % 4 {
        1 => Stored::Blob(input.0),
        _ => Stored::Text(&text),
    };
    let mut rows = ROWS.lock().unwrap_or_else(PoisonError::into_inner);
    if rows.is_none() {
        *rows = Rows::new();
    }
    rows.as_ref().and_then(|rows| rows.tried(which, value)) == Some(true)
}
