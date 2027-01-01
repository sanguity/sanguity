//! Making a backup (`backup.create`): the files as they are, sealed where they are sealed, then a copy of the
//! database, the server's own files, the receiver's, and last the manifest. Each file is hashed from the bytes that
//! are written. It is made as `<name>.part` and takes its name once all of it is on disk.

use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::fmt;
use std::fs::{self, File, Metadata};
use std::io::{self, ErrorKind, Read, Write};
use std::os::unix::fs::{FileExt, MetadataExt};
use std::path::{Path, PathBuf};

use flate2::Compression;
use flate2::write::GzEncoder;
use pycompat::json::{Object, Value};
use sha2::{Digest, Sha256};
use tar::{EntryType, Header};
use vault::key::Keyring;
use vault::seal;
use zeroize::Zeroizing;

use crate::backup::manifest::{self, Done, FORMAT, Names, number};
use crate::backup::names::{CONTENTS, DATABASE, MANIFEST, PART, SERVER, SNAPSHOT, name_at, within};
use crate::backup::read::{Limits, Tally, values};
use crate::backup::{BackupError, Lacks, Now, Over, Shortfall, Shown, receiver};
use crate::error::StoreError;
use crate::files::{self, Entry, Found, Held, Work, reached};
use crate::open::{self, Store};

/// Times the database is copied again while files it names are removed as they are read
const TRIES: usize = 3;
/// The most one of the server's own files is read at: settings, a certificate or its key
const MOST_SERVER_FILE: u64 = 8 << 20;
/// The server's settings, by their name in the data folder
const SETTINGS: &str = "server-settings.json";
/// What a tar is padded to a whole number of, as Python writes it
const RECORD: u64 = 10_240;
const BLOCK: u64 = 512;

/// One of the server's own files: `name` is where it lies in the data folder (`server-settings.json`, `tls/key.pem`)
pub struct ServerFile {
    pub name: String,
    pub path: PathBuf,
    /// Whether it is sealed in the backup, as a certificate's key is
    pub sealed: bool,
}

/// The watch receiver's folder, and the profiles' places in it that are asked for: a slot is empty for the receiver's
/// own, else the number of its folder under `profiles/`
pub struct Receiver {
    pub folder: PathBuf,
    pub slots: Vec<String>,
}

/// What a backup takes from outside the database and the data folder's own folders: the caller says where it is
#[derive(Default)]
pub struct What {
    pub server: Vec<ServerFile>,
    pub watch: Option<Receiver>,
    /// Whether the app sees the receiver's folder, to say why there is no data of it
    pub watch_seen: bool,
}

/// A backup that was made
#[must_use]
#[derive(Clone, PartialEq, Eq)]
pub struct Made {
    pub name: String,
    pub bytes: u64,
    pub lacks: Lacks,
    /// Server files left out: unreadable, under a name no backup takes, or a key file
    pub left_out: u64,
    /// Files under `profiles/` that are not sealed, taken as they are
    pub plain: u64,
    /// How near it is to the nearest of its limits, in percent
    pub limit_percent: u8,
    /// By slot of the receiver's, where something of it was left out or not counted
    pub short: BTreeMap<String, Shortfall>,
}

impl fmt::Debug for Made {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Made")
            .field("bytes", &self.bytes)
            .field("lacks", &self.lacks)
            .field("left_out", &self.left_out)
            .field("plain", &self.plain)
            .field("limit_percent", &self.limit_percent)
            .field("short", &self.short)
            .finish_non_exhaustive()
    }
}

/// The `.part` being written, removed as it is dropped: only while the file of that name is still the one made, and
/// not another run's
struct Part<'a> {
    folder: &'a Held,
    name: String,
    made: Found,
}

impl Part<'_> {
    fn is_the_one_made(&self) -> bool {
        self.folder
            .found(&self.name)
            .is_ok_and(|found| found.same(&self.made))
    }
}

impl Drop for Part<'_> {
    fn drop(&mut self) {
        if self.is_the_one_made() {
            self.folder.remove(&self.name).ok(); // weakened: the next start clears what stays
        }
    }
}

/// The archive being written
pub(crate) struct Archive<'a> {
    to: GzEncoder<File>,
    /// Bytes of tar written, before they are compressed
    written: u64,
    mtime: u64,
    /// Members written
    order: u32,
    /// What it has come to of what a check takes
    pub(crate) limits: Limits,
    pub(crate) tally: Tally,
    done: u64,
    total: u64,
    progress: &'a mut dyn FnMut(u64, u64),
}

impl Archive<'_> {
    fn put(&mut self, bytes: &[u8]) -> Result<(), StoreError> {
        self.to.write_all(bytes)?;
        self.written += bytes.len() as u64;
        Ok(())
    }

    fn pad(&mut self, whole: u64) -> Result<(), StoreError> {
        let mut left = self.written.next_multiple_of(whole) - self.written;
        let zeros = [0; BLOCK as usize];
        while left > 0 {
            let some = left.min(BLOCK);
            self.put(zeros.get(..some as usize).unwrap_or(&zeros))?;
            left -= some;
        }
        Ok(())
    }

    fn header(&mut self, name: &[u8], size: u64, kind: EntryType) -> Result<(), StoreError> {
        let mut header = Header::new_ustar();
        header.set_entry_type(kind);
        header.set_mode(0o600);
        header.set_uid(0);
        header.set_gid(0);
        header.set_size(size);
        header.set_mtime(self.mtime);
        let field = &mut header.as_old_mut().name;
        field
            .iter_mut()
            .zip(name)
            .for_each(|(to, from)| *to = *from);
        header.set_cksum();
        self.put(header.as_bytes())
    }

    /// Whether a member of `size` bytes is within the limits, with a manifest of `manifest` bytes after it
    pub(crate) fn fits(&self, name: &str, size: u64, manifest: u64) -> bool {
        let after = Some((MANIFEST, manifest));
        self.tally.fits(&self.limits, name, size, after)
    }

    /// Whether a manifest of `bytes` is within the limits, after what is written
    pub(crate) fn fits_manifest(&self, bytes: u64) -> bool {
        self.tally.fits(&self.limits, MANIFEST, bytes, None)
    }

    /// A member of `size` bytes read from `from`, hashed as they are written
    fn add(
        &mut self,
        name: &str,
        size: u64,
        from: &mut dyn Read,
        time: u64,
    ) -> Result<Done, BackupError> {
        self.tally
            .add(&self.limits, name, size)
            .map_err(BackupError::TooLarge)?;
        if name.len() > 100 || !name.is_ascii() {
            // Python's PAX: the name in a header of its own, `<its length> path=<name>\n`
            let rest = format!(" path={name}\n");
            let mut length = rest.len();
            while length != rest.len() + length.to_string().len() {
                length = rest.len() + length.to_string().len();
            }
            let record = format!("{length}{rest}");
            self.header(b"././@PaxHeader", record.len() as u64, EntryType::XHeader)?;
            self.put(record.as_bytes())?;
            self.pad(BLOCK)?;
        }
        let short: Vec<u8> = name
            .bytes()
            .map(|byte| if byte.is_ascii() { byte } else { b'?' })
            .collect();
        self.header(&short, size, EntryType::Regular)?;
        let mut hash = Sha256::new();
        let mut buffer = vec![0; 1 << 20];
        let mut left = size;
        while left > 0 {
            let most = usize::try_from(left)
                .unwrap_or(usize::MAX)
                .min(buffer.len());
            let room = buffer.get_mut(..most).unwrap_or_default();
            let got = match from.read(room) {
                Ok(0) => return Err(io::Error::from(ErrorKind::UnexpectedEof).into()),
                Ok(got) => got,
                Err(error) if error.kind() == ErrorKind::Interrupted => continue,
                Err(error) => return Err(error.into()),
            };
            let piece = buffer.get(..got).unwrap_or_default();
            hash.update(piece);
            self.put(piece)?;
            left = left.saturating_sub(got as u64);
            self.done += got as u64;
            (self.progress)(self.done, self.total.max(self.done));
        }
        self.pad(BLOCK)?;
        self.order += 1;
        Ok(Done {
            order: self.order,
            digest: hash.finalize().into(),
            time,
        })
    }

    /// [`Archive::add`], with the member listed for the manifest
    pub(crate) fn put_member(
        &mut self,
        names: &mut Names,
        name: String,
        size: u64,
        from: &mut dyn Read,
        time: u64,
    ) -> Result<(), BackupError> {
        let done = self.add(&name, size, from, time)?;
        names.insert(name, Some(done));
        Ok(())
    }

    fn finish(mut self) -> Result<File, StoreError> {
        self.put(&[0; 2 * BLOCK as usize])?;
        self.pad(RECORD)?;
        Ok(self.to.finish()?)
    }
}

/// The database and the files SQLite keeps beside it. None of them is ever opened as a file to be archived, by any
/// name: closing it would drop SQLite's locks
fn database_files(data: &Path) -> [PathBuf; 3] {
    ["", "-wal", "-shm"].map(|suffix| data.join(format!("{DATABASE}{suffix}")))
}

/// Whether an error says there is nothing there to read: no such name, or one that has become a link
pub(crate) fn not_there(error: &io::Error) -> bool {
    matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory)
        || error.raw_os_error() == Some(libc::ELOOP)
}

/// Whether what was found is one of the database's files, by whatever name
fn of_database(found: &Found, database: &[PathBuf]) -> bool {
    let is_one = |file: &PathBuf| files::found_at(file).is_some_and(|one| one.same(found));
    database.iter().any(is_one)
}

/// An ordinary file below `top` opened to be archived, never through a link; none where there is none, something
/// else, or one of the database's
pub(crate) fn ordinary(
    top: &Held,
    below: &str,
    database: &[PathBuf],
) -> Result<Option<(File, Metadata)>, StoreError> {
    let found = match top.found(below) {
        Ok(found) => found,
        Err(error) if not_there(&error) => return Ok(None),
        Err(error) => return Err(error.into()),
    };
    if !found.is_file() || of_database(&found, database) {
        return Ok(None);
    }
    let file = match top.file(below) {
        Ok(file) => file,
        Err(error) if not_there(&error) => return Ok(None),
        Err(error) => return Err(error.into()),
    };
    // asked again of what was opened, which another may have put there meanwhile. One that is the database's is never
    // closed, as that drops SQLite's locks: asked first, as whatever fails below closes it
    let opened = files::found_in(&file);
    if !opened.is_ok_and(|opened| !of_database(&opened, database)) {
        std::mem::forget(file);
        return Ok(None);
    }
    let found = file.metadata()?;
    Ok(found.is_file().then_some((file, found)))
}

/// Every ordinary file in the folder `under` `top`: its name below that folder with `prefix` before, and its name below
/// `top`, given to `take`. No link is taken or gone into. A folder that can't be listed is given to `unlisted`. A name
/// that isn't text is left out, and given to `unnamed` with what it is the name of
pub(crate) fn walk(
    top: &Held,
    under: &str,
    prefix: &str,
    take: &mut dyn FnMut(String, String),
    unlisted: &mut dyn FnMut(io::Error) -> Result<(), StoreError>,
    unnamed: &mut dyn FnMut(&OsStr, Entry),
) -> Result<(), StoreError> {
    let mut left = vec![(under.to_owned(), prefix.to_owned())];
    while let Some((below, name)) = left.pop() {
        let listed = top.folder(&below).and_then(|folder| {
            folder.each(&mut |part, kind| {
                let Some(part) = part.to_str() else {
                    unnamed(part, kind);
                    return;
                };
                let name = format!("{name}/{part}");
                let below = match below.as_str() {
                    "" => part.to_owned(),
                    below => format!("{below}/{part}"),
                };
                match kind {
                    Entry::Folder => left.push((below, name)),
                    Entry::File => take(name, below),
                    Entry::Other => {}
                }
            })
        });
        match listed {
            Ok(()) => {}
            Err(error) if not_there(&error) => {}
            Err(error) => unlisted(error)?,
        }
    }
    Ok(())
}

/// The folders a backup takes from the data folder besides the database: each of [`CONTENTS`] that is there, held, as it
/// may itself be a link. All under them is taken but the app's own temporaries
struct DataFiles {
    tops: BTreeMap<&'static str, Held>,
    /// How many files no backup can hold
    unnamed: u64,
}

impl DataFiles {
    /// The folders, with each file in them put into `names` as one to be read, where it isn't there
    fn list(data: &Path, names: &mut Names) -> Result<Self, StoreError> {
        let mut files = Self {
            tops: BTreeMap::new(),
            unnamed: 0,
        };
        for top in CONTENTS {
            let held = match Held::open(&data.join(top)) {
                Ok(held) => held,
                Err(error) if not_there(&error) => continue,
                Err(error) => return Err(error.into()),
            };
            // one deeper or longer than a check takes is left out, and counted as one no backup can hold
            let mut long = 0;
            let mut take = |name: String, _: String| {
                if files::left_out_of_backups(&name) {
                } else if within(&name) {
                    names.entry(name).or_insert(None);
                } else {
                    long += 1;
                }
            };
            let mut fault = |error: io::Error| Err(error.into());
            let mut unnamed = |_: &OsStr, _| files.unnamed += 1;
            walk(&held, "", top, &mut take, &mut fault, &mut unnamed)?;
            files.unnamed += long;
            files.tops.insert(top, held);
        }
        Ok(files)
    }

    /// The top a name is under, and the name below it
    fn place<'n>(&self, name: &'n str) -> Option<(&Held, &'n str)> {
        let (top, below) = name.split_once('/')?;
        Some((self.tops.get(top)?, below))
    }

    fn bytes(&self, names: &Names) -> u64 {
        let size = |name: &String| {
            let (top, below) = self.place(name)?;
            Some(top.found(below).ok()?.len())
        };
        names.keys().filter_map(size).sum()
    }
}

/// What a server file holds, of at most [`MOST_SERVER_FILE`] bytes and one more. Its path may lead through links; what
/// they lead to has to be in the data folder `root`, held as `data`, outside what a backup takes or a restore
/// replaces (`backup._server_rel`), and not one of the database's files
fn server_file(
    data: &Held,
    root: &Path,
    path: &Path,
    database: &[PathBuf],
) -> Option<Zeroizing<Vec<u8>>> {
    let resolved = fs::canonicalize(path).ok()?;
    let below = resolved.strip_prefix(root).ok()?.to_str()?;
    if replaced(below) {
        return None;
    }
    let (file, _) = ordinary(data, below, database).ok()??;
    // room for all that is read, so that no copy of a key's bytes is left behind as it grows
    let mut bytes = Zeroizing::new(Vec::with_capacity(
        usize::try_from(MOST_SERVER_FILE + 2).ok()?,
    ));
    file.take(MOST_SERVER_FILE + 1)
        .read_to_end(&mut bytes)
        .ok()?;
    Some(bytes)
}

/// Whether a name below the data folder is one a backup takes or a restore replaces already
fn replaced(name: &str) -> bool {
    let top = name.split('/').next().unwrap_or_default();
    CONTENTS.contains(&top) || top.starts_with(DATABASE)
}

/// Whether a file's first four bytes are those of a sealed one
pub(crate) fn is_sealed(head: &[u8]) -> bool {
    matches!(head.get(..4), Some(b"SGE1" | b"SGS1"))
}

/// The server's own files by name: the last path a name was given with, sealed where any entry for it says so. Those
/// whose name no backup takes are counted
fn server_names(given: &[ServerFile]) -> (Vec<(&str, &Path, bool)>, u64) {
    let mut found: Vec<(&str, &Path, bool)> = Vec::new();
    let mut at = BTreeMap::new();
    let mut left_out = 0;
    for file in given {
        let name = file.name.as_str();
        let member = format!("{SERVER}/{name}");
        if !within(&member) || replaced(name) || name == "app.lock" || name.contains('\\') {
            left_out += 1;
            continue;
        }
        let next = found.len();
        match found.get_mut(*at.entry(name).or_insert(next)) {
            Some(had) => *had = (name, &file.path, had.2 || file.sealed),
            None => found.push((name, &file.path, file.sealed)),
        }
    }
    (found, left_out)
}

/// The server's own files into the archive. Returns how many were left out
fn add_server(
    archive: &mut Archive<'_>,
    names: &mut Names,
    given: &[ServerFile],
    ring: &Keyring,
    data: &Path,
    database: &[PathBuf],
) -> Result<u64, BackupError> {
    let root = fs::canonicalize(data)?;
    let data = Held::open(&root)?;
    let (files, mut left_out) = server_names(given);
    for (name, path, sealed) in files {
        match server_file(&data, &root, path, database) {
            // never the key file, by whatever name it was given
            Some(bytes)
                if bytes.len() as u64 <= MOST_SERVER_FILE && Keyring::parse(&bytes).is_err() =>
            {
                // a certificate's file may hold its key too, on a line that says so
                let key = bytes.windows(16).any(|some| some == b"PRIVATE KEY-----");
                // 0.4.2 puts the settings back as the member holds them, without unsealing
                let bytes = if name != SETTINGS && (sealed || key) {
                    Zeroizing::new(seal::seal(ring.current(), &bytes).map_err(StoreError::from)?)
                } else {
                    bytes
                };
                let size = bytes.len() as u64;
                let name = format!("{SERVER}/{name}");
                archive.put_member(names, name, size, &mut bytes.as_slice(), 0)?;
            }
            _ => left_out += 1,
        }
    }
    Ok(left_out)
}

/// A file of `names` that another is in, as in a folder: a file that became one, or a folder that became a file, while
/// they were read
fn twofold(names: &Names) -> Option<&str> {
    let is_file = |name: &str| names.get(name).is_some_and(Option::is_some);
    names
        .iter()
        .filter(|(_, done)| done.is_some())
        .flat_map(|(name, _)| name.match_indices('/').filter_map(|(at, _)| name.get(..at)))
        .find(|folder| is_file(folder))
}

/// The `.part` of the first name from `now` on that nobody has, made
fn new_part(to: &Held, mut now: Now) -> Result<(Now, String, File), StoreError> {
    loop {
        let name = name_at(now).ok_or(StoreError::Io(ErrorKind::InvalidInput))?;
        if to.found(&name).is_err() {
            match to.new_file(&format!("{name}{PART}")) {
                Ok(file) => return Ok((now, name, file)),
                Err(StoreError::Io(ErrorKind::AlreadyExists)) => {}
                Err(error) => return Err(error),
            }
        }
        now.at = now.at.saturating_add(1);
    }
}

/// Gives the finished `.part` its name, which is never one that is taken. Another file of the part's name (made after
/// a start cleared this one) is never named a backup
fn named(part: &Part<'_>, name: &str) -> Result<(), StoreError> {
    if !part.is_the_one_made() {
        return Err(StoreError::Io(ErrorKind::NotFound));
    }
    let folder = part.folder;
    match folder.hard_link(&part.name, name) {
        Ok(()) => {}
        // a file system without hard links, as a phone's
        Err(error) if error.kind() != ErrorKind::AlreadyExists && folder.found(name).is_err() => {
            folder.rename(&part.name, name)?;
        }
        Err(error) => return Err(error.into()),
    }
    folder.sync();
    Ok(())
}

/// A copy of the database in a new file of the work folder, under a name nobody can guess, and that file held open
fn copy_of(store: &Store, work: &Work<'_>) -> Result<(String, File), StoreError> {
    let name = format!("copy-{}.db", files::unguessable()?);
    let file = work.held.new_file(&name)?;
    reached("copying");
    let size = store.copy_to(&work.path(&name))?;
    reached("copied");
    // the path led SQLite to the file that was made, and the copy is all of it
    if !work.has(&name, &file) || file.metadata()?.len() != size {
        return Err(StoreError::Io(ErrorKind::InvalidData));
    }
    Ok((name, file))
}

/// Makes a backup of `store`'s folder in `to`, the app's own user's alone, telling `progress` the bytes done and those
/// there are. The caller can write while it runs: nothing is held that a writer waits for.
///
/// The database is copied first and the files read after it: a row is saved after the file it names is written, and a
/// file is removed after its row is gone. Where one went while they were read, the database is copied again, and the
/// files new since are read too.
///
/// Beside the app (`Store::beside`) the backup takes its name only if the app still has the folder
pub fn create(
    store: &Store,
    to: &Path,
    what: &What,
    now: Now,
    limits: &Limits,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Made, BackupError> {
    store.still_beside()?;
    // its database and its files are one folder's
    let folder = store.folder();
    files::make_folders(to)?;
    // SQLite opens no path with a link in it
    let to = fs::canonicalize(to)?;
    let backups = Held::open(&to)?;
    let (now, name, part_file) = new_part(&backups, now)?;
    let part = Part {
        folder: &backups,
        name: format!("{name}{PART}"),
        made: files::found_in(&part_file)?,
    };
    let work = Work::make(&backups, &to, SNAPSHOT)?;

    let data = folder.data();
    let database = database_files(data);
    let mut names = Names::new();
    let mut first = Some(DataFiles::list(data, &mut names)?);
    // said before anything is written, the database and the manifest counted too
    if names.len() as u64 + 2 > limits.members {
        return Err(BackupError::TooLarge(Over::Members));
    }
    let mut watch = receiver::list(what.watch.as_ref(), limits.members);
    let size = |path: &Path| fs::symlink_metadata(path).map_or(0, |found| found.len());
    let total = size(&data.join(DATABASE))
        + first.as_ref().map_or(0, |first| first.bytes(&names))
        + watch.bytes();
    let mut archive = Archive {
        // level 6, where Python's `tarfile` has 9: on ten years of made-up records 9 took half as long again (0.49 s
        // against 0.32 s) for an archive 0.03% smaller
        to: GzEncoder::new(part_file, Compression::default()),
        written: 0,
        mtime: u64::try_from(now.at).unwrap_or_default(),
        order: 0,
        limits: *limits,
        tally: Tally::default(),
        done: 0,
        total,
        progress,
    };

    let mut missing = BTreeMap::new();
    let (mut schema, mut counts) = (0, BTreeMap::new());
    let (mut unnamed, mut plain) = (0, 0);
    let mut copy: Option<(String, File, u64)> = None;
    for _ in 0..TRIES {
        if first.take().is_none() {
            // what the last round listed and didn't find is forgotten
            names.retain(|_, done| done.is_some());
            DataFiles::list(data, &mut names)?;
        }
        if let Some((old, ..)) = copy.take() {
            work.held.remove(old)?;
        }
        let (into, file) = copy_of(store, &work)?;
        let db = open::quiet(&work.path(&into), false)?;
        schema = db
            .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
            .map_err(StoreError::from)?;
        counts = manifest::tables(&db)?;
        let listed = DataFiles::list(data, &mut names)?;
        unnamed = listed.unnamed;
        for (name, done) in names.iter_mut().filter(|(_, done)| done.is_none()) {
            // removed since the list was made: taken again below
            let Some((top, below)) = listed.place(name) else {
                continue;
            };
            let Some((mut file, found)) = ordinary(top, below, &database)? else {
                continue;
            };
            let mut time = 0;
            if name.starts_with("build/") {
                let nanos = found
                    .mtime()
                    .saturating_mul(1_000_000_000)
                    .saturating_add(found.mtime_nsec());
                time = u64::try_from(nanos).unwrap_or_default();
            }
            if name.starts_with("profiles/") {
                let mut head = [0; 4];
                let got = file.read_at(&mut head, 0)?;
                plain += u64::from(!head.get(..got).is_some_and(is_sealed));
            }
            *done = Some(archive.add(name, found.len(), &mut file, time)?);
        }
        let gone = names.iter().any(|(name, done)| {
            // one of the database's by another name is never taken, and no reason to look again
            let kept_out = || {
                let found = listed.place(name);
                let found = found.and_then(|(top, below)| top.found(below).ok());
                found.is_some_and(|found| of_database(&found, &database))
            };
            done.is_none() && !kept_out()
        });
        let have = |name: &str| names.get(name).is_some_and(Option::is_some);
        missing = manifest::named_files(&db, &store.keys, folder, &have, limits.values)?;
        drop(db);
        reached("asked");
        // what was asked was asked of the copy made
        if !work.has(&into, &file) {
            return Err(StoreError::Io(ErrorKind::InvalidData).into());
        }
        let length = file.metadata()?.len();
        copy = Some((into, file, length));
        if !gone && missing.is_empty() {
            break;
        }
    }
    let (into, mut file, length) = copy.ok_or(StoreError::Io(ErrorKind::NotFound))?;
    archive.put_member(&mut names, DATABASE.to_owned(), length, &mut file, 0)?;
    // the work folder stays for the receiver's part
    work.held.remove(into)?;
    let (given, ring) = (&what.server, &store.keys);
    let left_out = add_server(&mut archive, &mut names, given, ring, data, &database)?;
    names.retain(|_, done| done.is_some());
    if let Some(name) = twofold(&names) {
        return Err(BackupError::Unexpected(Shown::new(name)));
    }

    let (date, [hour, minute, second]) =
        now.wall().ok_or(StoreError::Io(ErrorKind::InvalidInput))?;
    let mut head = Object::new();
    head.insert("format", number(FORMAT.unsigned_abs()));
    let created = format!("{date}T{hour:02}:{minute:02}:{second:02}");
    head.insert("created", Value::Str(created));
    head.insert("schema", number(u64::try_from(schema).unwrap_or_default()));
    head.insert("files", Value::Null);
    head.insert("counts", manifest::sealed_counts(&counts, ring)?);
    let times = names.keys().any(|name| name.starts_with("build/"));
    let why = if what.watch_seen { "none" } else { "unseen" };
    let why = Value::Str(why.to_owned());
    // the receiver's data gets what the records leave: the manifest as long as it is without any of its files
    let mut room = {
        let mut head = head.clone();
        if watch.slots.is_empty() {
            head.insert("no_watch", why.clone());
        } else {
            let (watched, left) = receiver::at_most(&watch);
            head.insert("watch", watched);
            head.insert("watch_left_out", left);
        }
        if times {
            head.insert("times", Value::Null);
        }
        head.insert("mark", Value::Str(vault::manifest::mark(ring, &[0; 32])));
        head.insert("seal", manifest::sealed("seal", ring, &"0".repeat(64))?);
        let text = manifest::indented_listing(&head, &names);
        receiver::Manifest {
            bytes: text.len() as u64,
            values: values(text.as_bytes()),
        }
    };
    receiver::fit(&mut watch, &archive, &mut room);
    let taken = receiver::add(
        watch,
        &mut archive,
        &mut names,
        room,
        ring,
        &database,
        &work,
    )?;
    drop(work);

    if taken.watch.is_empty() {
        head.insert("no_watch", why);
    } else {
        head.insert("watch", Value::Object(taken.watch));
    }
    if !taken.left_out.is_empty() {
        head.insert("watch_left_out", Value::Object(taken.left_out));
    }
    if times {
        head.insert("times", Value::Null);
    }
    // the mark goes in first: the seal is over it too, as 0.4.2 reads a seal
    let digest = manifest::listed_digest(&head, &names);
    head.insert("mark", Value::Str(vault::manifest::mark(ring, &digest)));
    let digest = manifest::digest_listing(&head, &names);
    head.insert("seal", manifest::sealed("seal", ring, &digest)?);
    let text = manifest::indented_listing(&head, &names);
    drop(names);
    let held = values(text.as_bytes());
    if held > limits.values {
        return Err(BackupError::TooLarge(Over::Manifest));
    }
    archive.add(MANIFEST, text.len() as u64, &mut text.as_bytes(), 0)?;
    let limit_percent = archive.tally.percent(limits, held);
    let written = archive.finish()?;
    written.sync_all()?;
    let bytes = written.metadata()?.len();

    store.still_beside()?;
    {
        let lent = store.readers.take(store.wait)?;
        store.still_the_key(&lent.db)?;
    }
    named(&part, &name)?;
    let mut lacks = manifest::lacks(&missing);
    lacks.unnamed = unnamed;
    Ok(Made {
        name,
        bytes,
        lacks,
        left_out,
        limit_percent,
        plain,
        short: taken.short,
    })
}
