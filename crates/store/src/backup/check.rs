//! What a backup holds against what is there

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read, Seek, Write};
use std::path::Path;

use pycompat::json::{self, Object, Value};
use rusqlite::Connection;
use rusqlite::types::Value as Cell;
use vault::error::VaultError;
use vault::key::{KeyId, Keyring};
use vault::seal::{self, open_field};
use vault::stream;

use crate::backup::create::is_sealed;
use crate::backup::manifest;
use crate::backup::names::{CHECKING, DATABASE, MANIFEST, WATCH, is_slot};
use crate::backup::read::{self, Checked, hashed, walk, whole};
use crate::backup::{BackupError, Lacks, Now, Origin, Shortfall, Shown};
use crate::error::{Refusal, StoreError};
use crate::files::{self, Folder, Held, Work, reached};
use crate::gate;
use crate::lock::{self, Holder};
use crate::open::{self, Theirs};
use crate::reseal::Keys;
use crate::restore::RestoreError;
use crate::restore::access::{self, Ready, Today};
use crate::restore::swap::no_start;
use crate::schema::{self, VERSION};

/// A kind of name in the database that is never made so
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Misnamed {
    Photo,
    Card,
    Upload,
    PhoneFolder,
}

/// One thing that is wrong with a backup
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Problem {
    /// It couldn't be unpacked into a temporary folder
    Unpacking(BackupError),
    /// A file came out different from its checksum
    Changed(Shown),
    /// Made by a newer version: its schema
    Newer(u64),
    /// Made by an older version, which this one doesn't restore
    Older(u64),
    /// The database keeps its text in another encoding than Sanguity's
    OtherEncoding,
    /// A note, a list or a value of the database is longer than is read
    TooLong,
    /// A file sealed with a key this install doesn't have
    FileKey(Shown),
    /// This install's keys don't open its files
    OtherKey,
    DatabaseDamaged,
    DatabaseUnreadable,
    /// The database was asked for longer than it is given
    DatabaseTooSlow,
    /// SQLite would only read the database, by what its first page says: no start gets past its first write
    DatabaseReadOnly,
    /// This many rows are of something the database never gave the number of, as a profile, an account or an import: the
    /// next one added would have them
    NeverGiven(u64),
    /// This many row numbers and counts of numbers given out are higher than anything the app counts to
    NumbersTooHigh(u64),
    /// A yes or no of an account, a session or a link is neither, so the rows couldn't be read
    Flags,
    /// This many documents have a path that isn't sealed, or that is in another profile's folder
    DocumentPaths(u64),
    /// No start would take the data folder with this database
    NoStart(Refusal),
    /// The database isn't the version the manifest says
    WrongVersion,
    /// The database has this many things Sanguity never makes
    Foreign(u64),
    Misnamed(Vec<Misnamed>),
    /// Nothing says 0.4.2 had finished starting on the database
    NotSettled,
    /// This install's keys don't open the database
    DatabaseKey,
    /// The manifest's row counts can't be read
    CountsUnreadable,
    /// The manifest has no row counts: the key couldn't be read when it was made
    NoCounts,
    Rows {
        table: String,
        has: u64,
        had: u64,
    },
    /// Files the database names that aren't in it
    Lacks(Lacks),
    WatchCountsUnreadable {
        slot: String,
    },
    WatchMissing {
        slot: String,
    },
    WatchDamaged {
        slot: String,
    },
    WatchKey {
        slot: String,
    },
    WatchUnreadable {
        slot: String,
    },
    /// A receiver's database with something the receiver never makes
    WatchForeign {
        slot: String,
    },
    /// `table` is none for the one an admin is not told of
    WatchRows {
        slot: String,
        table: Option<String>,
        has: u64,
        had: u64,
    },
}

/// Why a receiver's database was not counted, of which nothing else can then be said
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    /// It is larger than one that is checked
    TooLarge,
    /// It was asked for longer than it is given
    TookTooLong,
}

/// A receiver's database that was not counted
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Uncounted {
    pub slot: String,
    pub why: Why,
}

/// What keeps a receiver's database from being counted
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Trouble {
    Wrong(Problem),
    Uncounted(Why),
}

/// Rows the backup has, and those its manifest says it had
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Count {
    pub backup: u64,
    pub expected: Option<u64>,
}

/// The receiver's data in a backup, summed over the profiles
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Watched {
    pub profiles: u64,
    /// The latest save of any profile's database
    pub saved: Option<String>,
    /// Uploads after their profile's last save
    pub after: u64,
    /// By word: `readings`, `sleep`, `workouts`, `ecgs` and `uploads`
    pub counts: BTreeMap<&'static str, Count>,
}

/// What a check found
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Report {
    pub ok: bool,
    pub problems: Vec<Problem>,
    /// To be said before the yes to restoring it. It says nothing against the backup
    pub origin: Origin,
    pub created: String,
    pub schema: u64,
    pub files: u64,
    /// Files under `profiles/` that are not sealed. It says nothing against the backup: 0.4.2 takes them
    pub plain: u64,
    /// Why it has no phone and watch data: `none` or `unseen`
    pub no_watch: Option<&'static str>,
    /// By table
    pub counts: BTreeMap<String, Count>,
    /// The rows there are now, of the tables a check names
    pub now: BTreeMap<String, u64>,
    pub changed: bool,
    pub watch: Option<Watched>,
    /// By slot, what of the receiver's the backup was made without. It says nothing against the backup
    pub short: BTreeMap<String, Shortfall>,
    /// The receiver's databases that were not counted. It says nothing against the backup either
    pub uncounted: Vec<Uncounted>,
}

impl fmt::Debug for Report {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Report")
    }
}

/// The most a sealed file is read into memory at to try the keys on it; a larger one that is sealed whole is not tried
const MOST_TRIED: u64 = 256 << 20;
/// The tables a check shows the rows of as they are now
const SHOWN: [&str; 6] = [
    "documents",
    "events",
    "imports",
    "profiles",
    "results",
    "users",
];
/// The receiver's tables a check names in words, and the rows each counts
const WORDS: [(&str, &[&str]); 4] = [
    (
        "readings",
        &["samples", "buckets", "hae_points", "hae_vitals", "glucose"],
    ),
    ("sleep", &["sleep", "hae_sleep"]),
    ("workouts", &["exercise"]),
    ("ecgs", &["ecg"]),
];

/// Unpacks into `work`, a new folder, each file of the backup but the manifest, each checked against its digest on
/// what was written. The database takes the name `database`; its file is returned, held open
fn unpack(
    checked: &Checked<'_>,
    work: &Work<'_>,
    database: &str,
) -> Result<(Vec<Problem>, Option<File>), BackupError> {
    let mut problems = Vec::new();
    let mut kept = None;
    let unpacked = walk(&checked.path, &checked.limits, |name, _, from| {
        if name == MANIFEST {
            return Ok::<_, BackupError>(());
        }
        let changed = || Problem::Changed(Shown(name.to_owned()));
        // a file the manifest didn't list is not put anywhere
        let Some(digest) = checked.digests.get(name) else {
            problems.push(changed());
            return Ok(());
        };
        reached("unpacking");
        let target = if name == DATABASE { database } else { name };
        let mut to = work.held.new_file(target)?;
        let written = hashed(from, |piece| to.write_all(piece).map_err(BackupError::from))?;
        if written != *digest {
            problems.push(changed());
        }
        if name == DATABASE {
            kept = Some(to);
        }
        Ok(())
    })?;
    let gone = checked
        .digests
        .keys()
        .filter(|name| !unpacked.contains_key(*name));
    problems.extend(gone.map(|name| Problem::Changed(Shown(name.clone()))));
    Ok((problems, kept))
}

/// Whether these keys open the backup's sealed files: each says one of them, and one is opened to see
fn files_open(
    checked: &Checked<'_>,
    work: &Held,
    plain: &mut u64,
) -> Result<Option<Problem>, BackupError> {
    let ring = checked.keys;
    let mut tried = false;
    for name in checked.digests.keys().filter(|name| *name != DATABASE) {
        let mut file = work.file(name)?;
        let length = file.metadata()?.len();
        let mut head = Vec::new();
        (&mut file).take(8).read_to_end(&mut head)?;
        let (magic, id) = head.split_at_checked(4).unwrap_or_default();
        if !is_sealed(magic) {
            *plain += u64::from(name.starts_with("profiles/"));
            continue;
        }
        let known = id
            .first_chunk()
            .is_some_and(|id| ring.get(KeyId(*id)).next().is_some());
        if !known {
            return Ok(Some(Problem::FileKey(Shown(name.clone()))));
        }
        if tried || magic == b"SGE1" && length > MOST_TRIED {
            continue;
        }
        file.rewind()?;
        let opened = if magic == b"SGS1" {
            stream::Opener::new(file, ring).and_then(|mut from| from.next_chunk().map(|_| ()))
        } else {
            let mut sealed = Vec::new();
            file.take(MOST_TRIED).read_to_end(&mut sealed)?;
            seal::open(ring, &sealed).map(|_| ())
        };
        if opened.is_err() {
            return Ok(Some(Problem::OtherKey));
        }
        tried = true;
    }
    Ok(None)
}

/// The rows the manifest says there were: sealed, or plain as an older backup kept them; none where it has none
fn expected(
    counts: Option<&Value>,
    ring: &Keyring,
    values: usize,
) -> Result<Option<BTreeMap<String, u64>>, ()> {
    let read = |all: &Object| {
        all.iter()
            .map(|(table, rows)| Some((table.as_str().to_owned(), whole(Some(rows))?)))
            .collect::<Option<BTreeMap<_, _>>>()
            .ok_or(())
    };
    match counts {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(all)) => read(all).map(Some),
        Some(Value::Str(sealed)) => {
            let text = open_field(ring, sealed).map_err(|_| ())?;
            if !read::parsable(&text, values) {
                return Err(());
            }
            let options = json::Options {
                max_depth: 2,
                keep_decimals: false,
            };
            match json::read(&text, &options).map_err(|_| ())?.value {
                Value::Object(all) => read(&all).map(Some),
                _ => Err(()),
            }
        }
        Some(_) => Err(()),
    }
}

/// Each table either has, with the rows each has in it
fn differing<'a>(
    has: &'a BTreeMap<String, u64>,
    had: &'a BTreeMap<String, u64>,
) -> impl Iterator<Item = (&'a String, u64, u64)> {
    let tables: BTreeSet<&String> = has.keys().chain(had.keys()).collect();
    tables.into_iter().filter_map(move |table| {
        let (one, other) = (has.get(table), had.get(table));
        (one != other).then(|| {
            (
                table,
                one.copied().unwrap_or_default(),
                other.copied().unwrap_or_default(),
            )
        })
    })
}

/// Whether SQLite finds nothing wrong in the database
pub(crate) fn intact(db: &Connection) -> Result<bool, StoreError> {
    let said: String = db.query_row("PRAGMA integrity_check(1)", [], |row| row.get(0))?;
    Ok(said == "ok")
}

/// The unpacked database, checked. What is wrong that leaves nothing more to be asked is the error
fn database(
    checked: &Checked<'_>,
    work: &Work<'_>,
    name: &str,
    folder: &Folder,
    report: &mut Report,
) -> Result<(), Problem> {
    let unreadable = |error: StoreError| match error {
        StoreError::TookTooLong => Problem::DatabaseTooSlow,
        StoreError::Encoding => Problem::OtherEncoding,
        _ => Problem::DatabaseUnreadable,
    };
    let ring = checked.keys;
    let db = open::of_a_backup(&work.path(name), checked.limits.time).map_err(unreadable)?;
    let version: i64 = db
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(|error| unreadable(error.into()))?;
    if u64::try_from(version).ok() != Some(report.schema) {
        return Err(Problem::WrongVersion);
    }
    if version < VERSION {
        return Err(Problem::Older(report.schema));
    }
    // first: nothing that was put into the schema is run by what follows
    let foreign = crate::schema::foreign(&db, checked.limits.strict).map_err(unreadable)?;
    if let Some(found) = foreign {
        let count = found.changed.len() + found.lacking.len();
        return Err(Problem::Foreign(found.added + count as u64));
    }
    // the schema is Sanguity's: what the rows hold may now be as long as it is
    open::raise_length(&db).map_err(unreadable)?;
    if !open::writable(&db).map_err(unreadable)? {
        return Err(Problem::DatabaseReadOnly);
    }
    if !intact(&db).map_err(unreadable)? {
        return Err(Problem::DatabaseDamaged);
    }
    let wrong = manifest::misnamed(&db, ring, checked.limits.values).map_err(unreadable)?;
    if !wrong.is_empty() {
        report
            .problems
            .push(Problem::Misnamed(wrong.into_iter().collect()));
    }
    if gate::ready(&db).is_err() {
        report.problems.push(Problem::NotSettled);
    }
    let mut theirs = false;
    let sql = "SELECT v FROM meta NOT INDEXED WHERE k = 'pepper' LIMIT 1";
    manifest::each_row(&db, sql, |row| {
        if let [Cell::Text(pepper)] = row {
            theirs = !pepper.is_empty() && open_field(ring, pepper).is_err();
        }
    })
    .map_err(unreadable)?;
    if theirs {
        report.problems.push(Problem::DatabaseKey);
    }

    reached("counting");
    let has = manifest::tables(&db).map_err(unreadable)?;
    let counts = checked.manifest.get("counts");
    let had = expected(counts, ring, checked.limits.values).unwrap_or_else(|()| {
        report.problems.push(Problem::CountsUnreadable);
        None
    });
    // left out, the key not there to seal them; a manifest from before them has no such key
    if matches!(counts, Some(Value::Null)) {
        report.problems.push(Problem::NoCounts);
    }
    if let Some(had) = &had {
        for (table, has, had) in differing(&has, had) {
            report.problems.push(Problem::Rows {
                table: table.clone(),
                has,
                had,
            });
        }
    }
    report.counts = has
        .into_iter()
        .map(|(table, backup)| {
            let expected = had.as_ref().and_then(|had| had.get(&table)).copied();
            (table, Count { backup, expected })
        })
        .collect();

    let have = |name: &str| checked.digests.contains_key(name);
    let missing = manifest::named_files(&db, ring, folder, &have, checked.limits.values)
        .map_err(unreadable)?;
    if !missing.is_empty() {
        report
            .problems
            .push(Problem::Lacks(manifest::lacks(&missing)));
    }
    if report.problems.is_empty() {
        no_restore(&db, checked, folder, work)?;
    }
    Ok(())
}

/// What else a restore of the backup would refuse, asked as it does: a check passes none that is then refused. `db` is a
/// copy that is thrown away, and is written to
fn no_restore(
    db: &Connection,
    checked: &Checked<'_>,
    folder: &Folder,
    work: &Work<'_>,
) -> Result<(), Problem> {
    let mut keys = Keys::new(checked.keys);
    let most = schema::MOST_BROUGHT;
    no_start(db, checked, folder, &mut keys, most).map_err(|error| match error {
        RestoreError::Wrong(problem) => problem,
        RestoreError::Store(StoreError::Refused(refusal)) => Problem::NoStart(refusal),
        RestoreError::Store(StoreError::TookTooLong) => Problem::DatabaseTooSlow,
        _ => Problem::DatabaseUnreadable,
    })?;
    open::let_write(db)
        .and_then(|()| crate::schema::made_again(db))
        .map(drop)
        .map_err(|error| match error {
            StoreError::TookTooLong => Problem::DatabaseTooSlow,
            StoreError::Constraint => Problem::DatabaseDamaged,
            _ => Problem::DatabaseUnreadable,
        })?;
    // where nothing of today's accounts is kept, the backup's are the ones that have to be read
    let fit = access::flags_fit(db).map_err(|_| Problem::DatabaseUnreadable)?;
    if !fit && !keeps_todays(db, checked, folder, work) {
        return Err(Problem::Flags);
    }
    Ok(())
}

/// Whether a restore into the data folder would keep today's accounts, asked of a copy of its database as a restore asks
/// it. False where that can't be told
fn keeps_todays(db: &Connection, checked: &Checked<'_>, folder: &Folder, work: &Work<'_>) -> bool {
    let asked = || -> Result<bool, StoreError> {
        let data = fs::canonicalize(folder.data())?;
        let from = data.join(DATABASE);
        let length = fs::symlink_metadata(&from)?.len();
        // as the counts are read: the app may have the folder, and this process the database
        let today = live(&data).ok_or(StoreError::Busy)?;
        let name = format!("today-{}.db", files::unguessable()?);
        drop(work.held.new_file(&name)?);
        let to = work.path(&name);
        open::copied(&today, &to, open::allowed(checked.limits.time, length))?;
        drop(today);
        let ready = Ready {
            db,
            ring: checked.keys,
            // no time decides what today's database is
            now: Now { at: 0, offset: 0 },
            data: manifest::data_folders(&Folder::new(&data)),
        };
        Ok(matches!(access::today(&ready, Some(to))?, Today::Settled))
    };
    asked().is_ok_and(|kept| kept)
}

/// The slot a name under `watch/` belongs to (empty for the receiver's own), and whether it is its database or one of
/// its archived uploads
pub(crate) fn watch_file(name: &str) -> Option<(&str, bool)> {
    let below = name.strip_prefix(WATCH)?.strip_prefix('/')?;
    let (slot, rest) = match below.strip_prefix("profiles/") {
        Some(of) => of.split_once('/')?,
        None => ("", below),
    };
    if !is_slot(slot) {
        return None;
    }
    if rest == "watch.db" {
        Some((slot, true))
    } else {
        (rest.starts_with("raw/") && rest.ends_with(".json.gz")).then_some((slot, false))
    }
}

/// The rows of each table of a receiver's database that these keys open, or what is wrong with it
pub(crate) fn receivers(
    work: &Held,
    below: &str,
    slot: &str,
    ring: &Keyring,
    most: u64,
    theirs: &mut Theirs,
) -> Result<BTreeMap<String, u64>, Trouble> {
    let slot = || slot.to_owned();
    let unreadable = || Trouble::Wrong(Problem::WatchUnreadable { slot: slot() });
    let read = || -> io::Result<Vec<u8>> {
        let file = work.file(below)?;
        let length = file.metadata()?.len().min(most).saturating_add(1);
        let mut sealed = Vec::with_capacity(usize::try_from(length).unwrap_or_default());
        file.take(most.saturating_add(1)).read_to_end(&mut sealed)?;
        Ok(sealed)
    };
    let sealed = read().map_err(|_| unreadable())?;
    if sealed.len() as u64 > most {
        return Err(Trouble::Uncounted(Why::TooLarge));
    }
    let plain = seal::open(ring, &sealed).map_err(|error| match error {
        VaultError::UnknownKey | VaultError::Damaged => {
            Trouble::Wrong(Problem::WatchKey { slot: slot() })
        }
        _ => unreadable(),
    })?;
    // one copy at a time beside SQLite's own
    drop(sealed);
    let trouble = |error: StoreError| match error {
        StoreError::TookTooLong => Trouble::Uncounted(Why::TookTooLong),
        _ => unreadable(),
    };
    let asked = theirs.ask(plain, |db| {
        if !crate::schema::only_stores(db)? {
            return Ok(Err(Problem::WatchForeign { slot: slot() }));
        }
        open::raise_length(db)?;
        // before anything is counted
        if !intact(db)? {
            return Ok(Err(Problem::WatchDamaged { slot: slot() }));
        }
        manifest::tables(db).map(Ok)
    });
    asked.map_err(trouble)?.map_err(Trouble::Wrong)
}

/// Each profile's database of the receiver's opens, is intact and has the rows the manifest says
fn watch(checked: &Checked<'_>, work: &Held, report: &mut Report) {
    let none = Object::new();
    let said = match checked.manifest.get("watch") {
        Some(Value::Object(said)) => said,
        _ => &none,
    };
    // by slot: whether there is a database, and the uploads
    let mut found: BTreeMap<&str, (bool, u64)> = BTreeMap::new();
    for name in checked.digests.keys() {
        if let Some((slot, database)) = watch_file(name) {
            let of = found.entry(slot).or_default();
            of.0 |= database;
            of.1 += u64::from(!database);
        }
    }
    if said.is_empty() && found.is_empty() {
        return;
    }
    let mut slots: Vec<&str> = said.keys().map(|slot| slot.as_str()).collect();
    slots.extend(found.keys());
    slots.sort_by_key(|slot| (slot.len(), *slot));
    slots.dedup();

    let mut watched = Watched {
        profiles: slots.len() as u64,
        saved: None,
        after: 0,
        counts: BTreeMap::new(),
    };
    let mut has: BTreeMap<String, u64> = BTreeMap::new();
    let mut had: BTreeMap<String, u64> = BTreeMap::new();
    let (mut uploads, mut uploaded) = (0u64, 0u64);
    let mut theirs = Theirs::new(checked.limits.time, checked.limits.watch_time);
    for slot in slots {
        let (database, raw) = found.get(slot).copied().unwrap_or_default();
        uploads = uploads.saturating_add(raw);
        let want = match said.get(slot) {
            Some(Value::Object(of)) => {
                uploaded = uploaded.saturating_add(whole(of.get("uploads")).unwrap_or_default());
                watched.after = watched
                    .after
                    .saturating_add(whole(of.get("after")).unwrap_or_default());
                if let Some(Value::Str(saved)) = of.get("saved")
                    && watched.saved.as_ref().is_none_or(|latest| saved > latest)
                {
                    watched.saved = Some(saved.clone());
                }
                expected(of.get("counts"), checked.keys, checked.limits.values).unwrap_or_else(
                    |()| {
                        report.problems.push(Problem::WatchCountsUnreadable {
                            slot: slot.to_owned(),
                        });
                        None
                    },
                )
            }
            _ => None,
        };
        for (table, rows) in want.iter().flatten() {
            let sum = had.entry(table.clone()).or_default();
            *sum = sum.saturating_add(*rows);
        }
        if !database {
            if want.is_some() {
                report.problems.push(Problem::WatchMissing {
                    slot: slot.to_owned(),
                });
            }
            continue;
        }
        let below = match slot {
            "" => format!("{WATCH}/watch.db"),
            slot => format!("{WATCH}/profiles/{slot}/watch.db"),
        };
        let most = checked.limits.watch_db;
        let got = match receivers(work, &below, slot, checked.keys, most, &mut theirs) {
            Ok(got) => got,
            Err(Trouble::Wrong(problem)) => {
                report.problems.push(problem);
                continue;
            }
            Err(Trouble::Uncounted(why)) => {
                let slot = slot.to_owned();
                report.uncounted.push(Uncounted { slot, why });
                continue;
            }
        };
        if let Some(want) = &want {
            for (table, rows, wanted) in differing(&got, want) {
                report.problems.push(Problem::WatchRows {
                    slot: slot.to_owned(),
                    // only a profile's owners and editors may know cycle records are kept
                    table: (table != "cycle").then(|| table.clone()),
                    has: rows,
                    had: wanted,
                });
            }
        }
        for (table, rows) in got {
            let sum = has.entry(table).or_default();
            *sum = sum.saturating_add(rows);
        }
    }
    let sum = |of: &BTreeMap<String, u64>, tables: &[&str]| {
        tables
            .iter()
            .filter_map(|table| of.get(*table))
            .fold(0, |sum: u64, rows| sum.saturating_add(*rows))
    };
    let known = !said.is_empty();
    for (word, tables) in WORDS {
        let count = Count {
            backup: sum(&has, tables),
            expected: known.then(|| sum(&had, tables)),
        };
        watched.counts.insert(word, count);
    }
    let count = Count {
        backup: uploads,
        expected: known.then_some(uploaded),
    };
    watched.counts.insert("uploads", count);
    report.watch = Some(watched);
}

/// The database in the data folder opened to be counted: as any reader where an app has the folder, else as the gate
/// looks at it, with nothing in the folder made or changed
fn live(data: &Path) -> Option<Connection> {
    let path = data.join(DATABASE);
    if lock::holder(data).ok()? != Holder::Nobody {
        return open::reading(&path).ok();
    }
    let waits = |suffix: &str| {
        let beside = data.join(format!("{DATABASE}{suffix}"));
        fs::symlink_metadata(beside).is_ok_and(|found| found.len() > 0)
    };
    // rows to be played back first: not to be read without changing the folder
    if waits("-journal") {
        return None;
    }
    open::quiet(&path, waits("-wal")).ok()
}

/// The rows there are now in the tables a check names, and none where there is no database
fn now(folder: &Folder) -> BTreeMap<String, u64> {
    let read = || {
        let data = fs::canonicalize(folder.data()).ok()?;
        manifest::tables(&live(&data)?).ok()
    };
    let mut counts = read().unwrap_or_default();
    counts.retain(|table, _| SHOWN.contains(&table.as_str()));
    counts
}

/// Unpacks into a new folder beside the backup and asks of what came out
fn looked(checked: &Checked<'_>, folder: &Folder, report: &mut Report) -> Result<(), BackupError> {
    // beside the backup as it is named, a link or not; SQLite opens no path with a link in it
    let parent = checked.path.parent();
    let parent = parent.filter(|up| !up.as_os_str().is_empty());
    let beside = fs::canonicalize(parent.unwrap_or(Path::new(".")))?;
    let held = Held::open(&beside)?;
    let work = Work::make(&held, &beside, CHECKING)?;
    let name = format!("db-{}.db", files::unguessable()?);
    let (problems, file) = unpack(checked, &work, &name)?;
    report.problems = problems;
    if !report.problems.is_empty() {
        return Ok(());
    }
    if let Some(problem) = files_open(checked, &work.held, &mut report.plain)? {
        report.problems.push(problem);
        return Ok(());
    }
    // what SQLite is asked of has to be the file that was unpacked, before and after
    let file = file.ok_or(BackupError::NoDatabase)?;
    let same = || match work.has(&name, &file) {
        true => Ok(()),
        false => Err(StoreError::Io(ErrorKind::InvalidData)),
    };
    same()?;
    let asked = database(checked, &work, &name, folder, report);
    reached("asked");
    same()?;
    if let Err(problem) = asked {
        // what was found before the time ran out may be for want of it
        if problem == Problem::DatabaseTooSlow {
            report.problems.retain(|one| *one != Problem::NotSettled);
        }
        report.problems.push(problem);
        return Ok(());
    }
    watch(checked, &work.held, report);
    report.now = now(folder);
    report.changed = report.now.iter().any(|(table, rows)| {
        report
            .counts
            .get(table)
            .is_some_and(|count| count.backup != *rows)
    });
    Ok(())
}

/// What the manifest says the backup was made without, by slot
pub(crate) fn short(manifest: &Object) -> BTreeMap<String, Shortfall> {
    let Some(Value::Object(slots)) = manifest.get("watch_left_out") else {
        return BTreeMap::new();
    };
    slots
        .iter()
        .filter_map(|(slot, left)| {
            let Value::Object(left) = left else {
                return None;
            };
            let short = Shortfall {
                database: matches!(left.get("database"), Some(Value::Bool(true))),
                uploads: whole(left.get("uploads")).unwrap_or_default(),
                folders: whole(left.get("folders")).unwrap_or_default(),
                uncounted: false,
            };
            Some((slot.as_str().to_owned(), short))
        })
        .collect()
}

/// Unpacks a backup into a temporary folder beside it, checks what came out, and removes the copy. The data folder is
/// only read, to show its counts beside the backup's
pub fn check(checked: &Checked<'_>, folder: &Folder) -> Report {
    let mut report = Report {
        origin: checked.origin(),
        created: checked.created().to_owned(),
        schema: checked.schema(),
        files: checked.files(),
        no_watch: match checked.manifest.get("no_watch") {
            Some(Value::Str(why)) if why == "none" => Some("none"),
            Some(Value::Str(why)) if why == "unseen" => Some("unseen"),
            _ => None,
        },
        short: short(&checked.manifest),
        ..Report::default()
    };
    if report.schema > VERSION.unsigned_abs() {
        report.problems.push(Problem::Newer(report.schema));
    } else if let Err(error) = looked(checked, folder, &mut report) {
        report.problems.push(Problem::Unpacking(error));
    }
    report.ok = report.problems.is_empty();
    report
}
