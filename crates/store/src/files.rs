//! Private files and folders: the one place that makes and removes them. What is made here is the app's own user's
//! alone from its first moment, and nothing here writes, reads or removes through a link that is the file or the folder
//! named. Links to folders on the way to it are followed, as 0.4.2 and the vault follow them.

use std::ffi::OsStr;
use std::fmt;
use std::fs::{self, DirBuilder, File, OpenOptions, Permissions};
use std::io::{self, ErrorKind, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

use vault::error::VaultError;
use vault::key::Keyring;
use vault::stream::{self, Sealer};

use crate::error::StoreError;
use crate::profiles;

/// The most a journal photo can be: `JOURNAL_PHOTO_MAX_MB`'s highest
pub const MOST_PHOTO: u64 = 25 << 20;
/// The most an insurance card's photo can be, which takes a journal photo's limit
pub const MOST_CARD: u64 = MOST_PHOTO;
/// The most one file of an upload can be: `UPLOAD_MAX_FILE_MB`'s highest
pub const MOST_UPLOAD: u64 = 4096 << 20;
/// The most one import's watch summary is read at
pub const MOST_WATCH: u64 = 256 << 20;

/// Ends a test's process where a stop would leave things half done. Nothing outside tests
pub(crate) fn reached(_step: &str) {
    #[cfg(test)]
    {
        // taken out while it runs, so that what it calls can reach a step too
        if let Some(mut hook) = HOOK.take() {
            hook(_step);
            HOOK.set(Some(hook));
        }
        if std::env::var(STOP_AT).as_deref() == Ok(_step) {
            std::process::exit(STOPPED);
        }
    }
}

/// What a test does at each step, in its own thread
#[cfg(test)]
pub(crate) type Hook = Box<dyn FnMut(&str)>;
#[cfg(test)]
thread_local!(pub(crate) static HOOK: std::cell::Cell<Option<Hook>> = const { std::cell::Cell::new(None) });
// Set by a test to stand in for a file system without hard links
#[cfg(test)]
thread_local!(pub(crate) static NO_LINKS: std::cell::Cell<bool> = const { std::cell::Cell::new(false) });

/// The name of a file the app stores: no folder in it
#[derive(Clone, PartialEq, Eq)]
pub struct Name(String);

impl Name {
    /// `backup._FILE_NAME`: ASCII letters, digits, `.`, `_` and `-`, a letter or digit first, 255 at most
    pub fn parse(name: &str) -> Option<Name> {
        let good = name.len() <= 255
            && name.starts_with(|first: char| first.is_ascii_alphanumeric())
            && name
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'));
        good.then(|| Name(name.to_owned()))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Name {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Name")
    }
}

/// The data folder, and where in it each kind of file is
#[derive(Clone)]
pub struct Folder {
    data: PathBuf,
}

impl Folder {
    pub fn new(data: impl Into<PathBuf>) -> Self {
        Self { data: data.into() }
    }

    pub fn data(&self) -> &Path {
        &self.data
    }

    pub fn profile(&self, profile: i64) -> PathBuf {
        self.data.join("profiles").join(profile.to_string())
    }

    pub fn upload(&self, profile: i64, id: i64, name: &Name) -> PathBuf {
        let uploads = self.profile(profile).join("uploads");
        uploads.join(id.to_string()).join(name.as_str())
    }

    pub fn photo(&self, profile: i64, name: &Name) -> PathBuf {
        self.profile(profile).join("journal").join(name.as_str())
    }

    pub fn card(&self, profile: i64, name: &Name) -> PathBuf {
        self.profile(profile).join("insurance").join(name.as_str())
    }

    /// One import's own watch summary; None is what was imported before imports were kept apart
    pub fn watch(&self, profile: i64, import: Option<i64>) -> PathBuf {
        let file = match import {
            Some(import) => format!("{import}.json"),
            None => "legacy.json".to_owned(),
        };
        self.profile(profile).join("watch/imports").join(file)
    }
}

impl fmt::Debug for Folder {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Folder")
    }
}

/// Makes a file that isn't there, open to write, mode 600 whatever the umask. Anything already by that name, a link
/// too, is refused
pub fn new_private(path: &Path) -> Result<File, StoreError> {
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    reached("opened");
    // the umask may have taken from the owner too
    file.set_permissions(Permissions::from_mode(0o600))?;
    Ok(file)
}

/// Makes the folder, and those on the way to it that aren't there, each mode 700
pub fn make_folders(path: &Path) -> Result<(), StoreError> {
    if path.is_dir() {
        return Ok(());
    }
    if let Some(parent) = path.parent().filter(|up| !up.as_os_str().is_empty()) {
        make_folders(parent)?;
    }
    match DirBuilder::new().mode(0o700).create(path) {
        Ok(()) => {
            reached("folder");
            fs::set_permissions(path, Permissions::from_mode(0o700))?;
            sync_folder_of(path);
            Ok(())
        }
        // another made it meanwhile
        Err(error) if error.kind() == ErrorKind::AlreadyExists && path.is_dir() => Ok(()),
        Err(error) => Err(error.into()),
    }
}

/// What `path` holds on disk. It opens and closes the file: never call it for a database a connection has
pub(crate) fn sync(path: &Path) -> io::Result<()> {
    File::open(path)?.sync_all()
}

/// The folder's record of a new name in it on disk too. As in Python, a folder that can't be opened or synced is no
/// failure: the file is in place
pub(crate) fn sync_folder_of(path: &Path) {
    let folder = path.parent().filter(|up| !up.as_os_str().is_empty());
    File::open(folder.unwrap_or(Path::new(".")))
        .and_then(|folder| folder.sync_all())
        .ok(); // weakened: the file is in place whether or not the folder syncs
}

/// Writes `path` anew, mode 600, through a temporary file beside it (`<name>.<12 hex>.tmp`), so that a failure or a
/// stop leaves the old file, or none, never part of one
pub fn write_private(path: &Path, bytes: &[u8]) -> Result<(), StoreError> {
    let mut random = [0; 6];
    getrandom::fill(&mut random).map_err(|_| VaultError::NoRandom)?;
    let mut name = path.as_os_str().to_owned();
    name.push(".");
    random
        .iter()
        .for_each(|byte| name.push(format!("{byte:02x}")));
    name.push(".tmp");
    let temporary = PathBuf::from(name);
    let mut file = new_private(&temporary)?;
    reached("made");
    let written = (|| {
        file.write_all(bytes)?;
        reached("written");
        file.sync_all()?;
        reached("synced");
        fs::rename(&temporary, path)
    })();
    if let Err(error) = written {
        fs::remove_file(&temporary).ok(); // weakened: the first error is the one to tell
        return Err(error.into());
    }
    reached("renamed");
    sync_folder_of(path);
    Ok(())
}

/// Seals `bytes` whole, as `crypto.write_file` does, and puts them at `path`
pub fn write_sealed(path: &Path, ring: &Keyring, bytes: &[u8]) -> Result<(), StoreError> {
    Ok(stream::write_file(path, ring, bytes)?)
}

/// Puts at `path` a sealed stream of what `fill` writes. Where `fill` fails, `path` is as it was
pub fn writer_sealed<E: From<VaultError>>(
    path: &Path,
    ring: &Keyring,
    fill: impl FnOnce(&mut Sealer<File>) -> Result<(), E>,
) -> Result<(), E> {
    stream::write_stream(path, ring, fill)
}

/// What a sealed file holds, of at most `most` bytes, all of it in memory: not for uploads, which [`reader_sealed`]
/// reads. A link and a file that isn't sealed are refused
pub fn open_sealed(path: &Path, ring: &Keyring, most: u64) -> Result<Vec<u8>, StoreError> {
    Ok(stream::read_file(path, ring, most)?)
}

/// Gives `take` what a sealed file holds, a piece at a time, of at most `most` bytes in all. A link and a file that
/// isn't sealed are refused. What was given before an error is part of a damaged file: keep nothing of it until `Ok`.
///
/// 0.4.2's import of an export seals each file whole, whatever its size (`server/export.py:1434`), and a file sealed
/// whole is read here up to [`stream::WHOLE_MOST`] alone: a document over 64 MiB from there is read with
/// [`open_sealed`] and its own limit
pub fn reader_sealed<E: From<VaultError>>(
    path: &Path,
    ring: &Keyring,
    most: u64,
    mut take: impl FnMut(&[u8]) -> Result<(), E>,
) -> Result<(), E> {
    let mut from = stream::open_file(path, ring, most)?;
    while let Some(piece) = from.next_chunk()? {
        take(piece)?;
    }
    Ok(())
}

/// Done where there is nothing there
fn gone(removed: io::Result<()>) -> Result<(), StoreError> {
    match removed {
        Err(error) if error.kind() != ErrorKind::NotFound => Err(error.into()),
        _ => Ok(()),
    }
}

/// Removes one file, or a link: never a folder
pub fn remove(path: &Path) -> Result<(), StoreError> {
    gone(fs::remove_file(path))
}

/// Removes a folder and all in it, or a file or a link. No link is followed
pub fn remove_tree(path: &Path) -> Result<(), StoreError> {
    match fs::symlink_metadata(path) {
        Ok(found) if found.is_dir() => gone(fs::remove_dir_all(path)),
        Ok(_) => remove(path),
        Err(error) => gone(Err(error)),
    }
}

pub(crate) fn rename(from: &Path, to: &Path) -> io::Result<()> {
    fs::rename(from, to)
}

/// Gives the file a second name, which is never one that is taken
pub(crate) fn hard_link(from: &Path, to: &Path) -> io::Result<()> {
    #[cfg(test)]
    if NO_LINKS.get() {
        return Err(ErrorKind::Unsupported.into());
    }
    fs::hard_link(from, to)
}

/// Removes one file's name
pub(crate) fn unlink(path: &Path) -> io::Result<()> {
    fs::remove_file(path)
}

/// Removes a folder that holds nothing, and fails on any other
pub(crate) fn remove_empty(path: &Path) -> io::Result<()> {
    fs::remove_dir(path)
}

/// Everything under `top`, but not `top` itself: each path, and what it is. A link is given and never gone into (but
/// `top` may be one), and what can't be listed or looked at is passed over. `seen` comes before a folder is listed
fn walk(top: &Path, seen: impl FnMut(&Path, &fs::Metadata)) {
    walk_telling(top, seen, |_| {});
}

/// [`walk`], `missed` told of each folder that can't be listed all of and each entry that can't be looked at. What is
/// gone meanwhile is neither
fn walk_telling(
    top: &Path,
    mut seen: impl FnMut(&Path, &fs::Metadata),
    mut missed: impl FnMut(&Path),
) {
    let mut left = vec![top.to_path_buf()];
    while let Some(folder) = left.pop() {
        let entries = match fs::read_dir(&folder) {
            Ok(entries) => entries,
            Err(error) => {
                if error.kind() != ErrorKind::NotFound {
                    missed(&folder);
                }
                continue;
            }
        };
        for entry in entries {
            let Ok(path) = entry.map(|entry| entry.path()) else {
                missed(&folder);
                continue;
            };
            match fs::symlink_metadata(&path) {
                Ok(found) => {
                    seen(&path, &found);
                    if found.is_dir() {
                        left.push(path);
                    }
                }
                Err(error) if error.kind() == ErrorKind::NotFound => {}
                Err(_) => missed(&path),
            }
        }
    }
}

/// Takes the rights of others from one file or folder. Says whether it did: a link is left alone, and so is what
/// isn't the app's to change.
///
/// By its path, as 0.4.2 does, and the file is never opened: SQLite's locks are the process's, and closing any handle
/// on the database or its `-shm` drops them all, so that another process could then write beside this one
fn tighten(path: &Path, found: &fs::Metadata) -> bool {
    let mode = found.permissions().mode();
    !found.is_symlink()
        && mode & 0o077 != 0
        && fs::set_permissions(path, Permissions::from_mode(mode & 0o700)).is_ok()
}

/// Everything in the data folder, and itself, readable by the app's own user alone (`atrest.keep_private`): files an
/// older version left 644 and folders 755. Returns how many were changed
pub fn keep_private(folder: &Folder) -> u64 {
    let mut changed = 0;
    let data = folder.data();
    if fs::symlink_metadata(data).is_ok_and(|found| tighten(data, &found)) {
        changed += 1;
    }
    walk(data, |path, found| {
        changed += u64::from(tighten(path, found))
    });
    changed
}

/// Whether a backup leaves a file of this name out: one being written, or left by a stop (`backup._data_files`)
pub fn left_out_of_backups(name: &str) -> bool {
    name.ends_with(".tmp")
}

/// Whether a file of this name is what a stop left: `<name>.<12 hex>.tmp` (the vault's and `crypto.write_file`'s) or,
/// where the app alone names the files, `<name>.tmp` (`crypto.StreamWriter`'s). Never the key file's own temporary
fn is_leftover(name: &OsStr, app_names: bool) -> bool {
    let Some(stem) = name.as_encoded_bytes().strip_suffix(b".tmp") else {
        return false;
    };
    let mut parts = stem.rsplitn(2, |&byte| byte == b'.');
    let random = parts.next().zip(parts.next()).is_some_and(|(hex, before)| {
        !before.is_empty()
            && hex.len() == 12
            && hex
                .iter()
                .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
    });
    random || (app_names && !stem.is_empty() && stem != b"data_key")
}

/// Removes what stopped writes left under `top`; `app_names` says, of a path below it, whether the app alone named it
fn clear(top: &Path, app_names: impl Fn(&Path) -> bool) -> u64 {
    let mut cleared = 0;
    walk(top, |path, found| {
        let below = path.strip_prefix(top).unwrap_or(path);
        let left = found.is_file()
            && path
                .file_name()
                .is_some_and(|name| is_leftover(name, app_names(below)));
        if left && remove(path).is_ok() {
            cleared += 1;
        }
    });
    cleared
}

/// Removes what stopped writes left in `build/` and in the profiles' folders, where the app writes files. In `build/`
/// and a profile's `imported/`, where files can have names of the person's own, only the shape with the random part
/// is one. Under the lock only, when nothing writes. Returns how many went
pub fn clear_temporaries(folder: &Folder) -> u64 {
    let build = clear(&folder.data().join("build"), |_| false);
    profiles::folders(folder.data())
        .iter()
        .map(|profile| clear(profile, |below| !below.starts_with("imported")))
        .fold(build, |all, more| all + more)
}

/// One file of the app's own folders
pub(crate) struct AppFile {
    pub(crate) path: PathBuf,
    /// Of the setup build
    pub(crate) build: bool,
    /// Of a profile's watch data
    pub(crate) watch: bool,
    /// A link to a file, which is not followed
    pub(crate) link: bool,
    /// One that 0.4.2 passes over: its name ends in `.tmp`, or a folder on the way to it starts with `.deleting-`
    pub(crate) passed: bool,
}

/// What [`app_files`] found
#[derive(Default)]
pub(crate) struct Listed {
    pub(crate) files: Vec<AppFile>,
    /// What may hold files and was not gone through: a folder or an entry that can't be listed or looked at, and a link
    /// to a folder, which is not followed
    pub(crate) missed: Vec<PathBuf>,
}

/// Every file the app wrote that holds records (`atrest._files`): those of `profiles/` and of the setup build at
/// `build`, but the temporary ones the app's own stopped writes leave and the database's own files under whatever name
pub(crate) fn app_files(folder: &Folder, build: &Path) -> Listed {
    let data = folder.data();
    // by number, never opened: closing any handle of ours on one of them would drop SQLite's locks
    let database: Vec<(u64, u64)> = ["sanguity.db", "sanguity.db-wal", "sanguity.db-shm"]
        .iter()
        .filter_map(|name| fs::symlink_metadata(data.join(name)).ok())
        .map(|found| (found.dev(), found.ino()))
        .collect();
    let mut listed = Listed::default();
    for (top, build) in [(data.join("profiles"), false), (build.to_path_buf(), true)] {
        let Listed { files, missed } = &mut listed;
        let mut linked = Vec::new();
        walk_telling(
            &top,
            |path, found| {
                if found.is_symlink() && path.is_dir() {
                    linked.push(path.to_path_buf());
                    return;
                }
                let link = found.is_symlink();
                if !(link || found.is_file()) || database.contains(&(found.dev(), found.ino())) {
                    return;
                }
                let below = path.strip_prefix(&top).unwrap_or(path);
                let mut parts = below.components();
                let profile = parts.next().map(|part| part.as_os_str().as_encoded_bytes());
                let inside = parts.next().map(|part| part.as_os_str().as_encoded_bytes());
                // where the app alone names the files (as in `clear_temporaries`)
                let app_names = !build && inside != Some(b"imported");
                if path
                    .file_name()
                    .is_some_and(|name| is_leftover(name, app_names))
                {
                    return;
                }
                let mut folders = below.components();
                let file = folders.next_back().map(|part| part.as_os_str());
                let passed = file.is_some_and(|name| name.as_encoded_bytes().ends_with(b".tmp"))
                    || folders.any(|part| {
                        let name = part.as_os_str().as_encoded_bytes();
                        name.starts_with(b".deleting-")
                    });
                // a profile's folder, under its own name or the one it has while its deletion is saved
                let numbered = profile.is_some_and(|name| {
                    let digits = name.strip_prefix(b".deleting-").unwrap_or(name);
                    digits.iter().all(u8::is_ascii_digit)
                });
                files.push(AppFile {
                    path: path.to_path_buf(),
                    build,
                    watch: !build && numbered && inside == Some(b"watch"),
                    link,
                    passed,
                });
            },
            |path| missed.push(path.to_path_buf()),
        );
        missed.append(&mut linked);
    }
    listed
}

/// The variable that names the step at which a test's process ends, and the code it ends with
#[cfg(test)]
pub(crate) const STOP_AT: &str = "STORE_STOP_AT";
#[cfg(test)]
pub(crate) const STOPPED: i32 = 9;

#[cfg(test)]
#[path = "../tests/unit/file_stops.rs"]
mod stops;
