//! The key file on disk, loaded, made and added to as `server/crypto.py` does: its text is [`Keyring::parse`]'s. Every
//! buffer here that holds the file is cleared when dropped; what else can't be cleared is said in [`crate::key`]. A key
//! file is read where it is an ordinary file, or a link to one.

use std::ffi::OsString;
use std::fs::{self, File, OpenOptions, Permissions};
use std::io::{self, ErrorKind, Read, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

use zeroize::Zeroizing;

use crate::base;
use crate::error::VaultError;
use crate::file;
use crate::key::{DataKey, KeyId, Keyring};

/// The two lines a new key file starts with
const HEAD: &str = "# Sanguity's encryption key. Back this file up somewhere other than the data: without it, the\n\
                    # records, documents and backups can't be read. One key per line; the first one encrypts.\n";
/// A new file is its owner's alone
const MODE: u32 = 0o600;

/// Whether a new key's place in the key file is on disk yet
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[must_use = "the new key is in use whether or not it is on disk yet"]
pub enum Added {
    /// The key file and the folder's record of it are on disk
    Safely,
    /// The key file holds the new key, and the folder's own sync failed
    NotYetOnDisk,
}

/// What [`make`] did
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[must_use = "a new key is in use whether or not it is on disk yet"]
pub enum Made {
    /// What was there is kept
    Kept,
    /// A new key file
    New(Added),
}

/// The keys of the key file at `path`, a link there followed
pub fn load(path: &Path) -> Result<Keyring, VaultError> {
    let mut file = open(path)?;
    Keyring::parse(&read(&mut file)?)
}

/// Make a key file with one new key (mode 600); true if it made one. A file with anything in it is kept; an empty one
/// holds no key (a first start stopped before it wrote the key), so it gets one. Two starts at once end with one key:
/// the second waits, and keeps the first's. A link isn't written through. `own` gives the file to the user who reads
/// it, before the key is in it: a start stopped in between leaves it empty, never a key its reader can't open. A file
/// that can't be written through to disk is emptied while its lock is held, and the next start makes a new one.
pub fn make(path: &Path, own: &dyn Fn(&Path) -> io::Result<()>) -> Result<Made, VaultError> {
    make_synced(path, own, &File::sync_all, &folder_synced, &locked)
}

/// [`make`], the new file written through to disk by `sync`
fn make_synced(
    path: &Path,
    own: &dyn Fn(&Path) -> io::Result<()>,
    sync: &dyn Fn(&File) -> io::Result<()>,
    _sync_folder: &dyn Fn(&Path) -> io::Result<()>,
    _lock: &dyn Fn(&File) -> bool,
) -> Result<Made, VaultError> {
    if fs::metadata(path).is_ok_and(|there| there.len() > 0 || !there.is_file()) {
        return Ok(Made::Kept);
    }
    fs::create_dir_all(folder(path)).map_err(failed)?;
    let (mut file, new) = match create(path) {
        Ok(file) => (file, true),
        // in its own place only: a link there is left as it is, never written through; a pipe isn't waited for
        Err(error) if error.kind() == ErrorKind::AlreadyExists => match OpenOptions::new()
            .write(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(path)
        {
            Ok(file) => (file, false),
            Err(error) if error.raw_os_error() == Some(libc::ELOOP) => return Ok(Made::Kept),
            Err(error) => return Err(failed(error)),
        },
        Err(error) => return Err(failed(error)),
    };
    if !locked(&file) && !new {
        return Ok(Made::Kept); // another start may be writing its key into it
    }
    let there = file.metadata().map_err(failed)?;
    if !there.is_file() || there.len() > 0 {
        return Ok(Made::Kept);
    }
    if !new {
        file.set_permissions(Permissions::from_mode(MODE))
            .map_err(failed)?;
    }
    own(path).map_err(failed)?;
    let key = new_key()?;
    let text = Zeroizing::new([HEAD.as_bytes(), key.as_bytes(), b"\n"].concat());
    if let Err(error) = file.write_all(&text) {
        // part of a key file would be kept for ever
        emptied(&file);
        return Err(failed(error));
    }
    // on disk before anything is sealed with it
    if let Err(error) = sync(&file) {
        emptied(&file);
        return Err(failed(error));
    }
    drop(file);
    // as in Python, a new file whose folder won't sync is made all the same
    match folder_synced(path) {
        Ok(()) | Err(_) => {} // weakened: the key is on disk, under a name a folder may not take a sync for
    }
    Ok(Made::New(Added::Safely))
}

/// Empties a key file that didn't come to disk whole, so that the next start fills it
fn emptied(file: &File) {
    match file.set_len(0).and_then(|()| file.sync_all()) {
        Ok(()) | Err(_) => {} // weakened: the first error is the one to tell
    }
}

/// Put a new key first in the key file (rotation), the older ones staying to read with. The new file is written beside
/// it, as `path` with `.tmp` added, given to its reader by `own` before a key is in it, and renamed over it once on
/// disk: stopped part-way, the old one is still there. Refused, with the key file unchanged, where it doesn't open, or
/// where rewriting it would change which keys it holds. A call that fails removes the `.tmp` it made.
///
/// One rotation waits for another, **without limit** while another process holds the lock: a command line should say
/// so first. Where the file can't be locked, a `.tmp` that is there may be another rotation's, half written, so it is
/// left and the call refused ([`VaultError::LeftoverFile`]); what is renamed is then only what this call wrote, as long
/// as no other rotation of the file has the lock. With the lock, a `.tmp` that is there was left by a stop and goes.
///
/// Where the folder's own sync fails after the rename, the new key is in use all the same, and the call says so
/// ([`Added::NotYetOnDisk`]).
///
/// As in Python, a link at `path` is replaced by a file of its own, and its target keeps the old keys.
pub fn add(path: &Path, own: &dyn Fn(&Path) -> io::Result<()>) -> Result<Added, VaultError> {
    add_synced(path, own, &folder_synced, &new_key)
}

/// [`add`], the folder written through to disk by `sync`
fn add_synced(
    path: &Path,
    own: &dyn Fn(&Path) -> io::Result<()>,
    sync: &dyn Fn(&Path) -> io::Result<()>,
    draw: &dyn Fn() -> Result<Zeroizing<String>, VaultError>,
) -> Result<Added, VaultError> {
    let (file, had) = open_locked(path)?;
    // the file holds the lock until the end
    add_to(path, own, had.then_some(file), sync, draw)
}

/// [`add`], with the key file if its lock is had
fn add_to(
    path: &Path,
    own: &dyn Fn(&Path) -> io::Result<()>,
    mut locked_file: Option<File>,
    sync: &dyn Fn(&Path) -> io::Result<()>,
    _draw: &dyn Fn() -> Result<Zeroizing<String>, VaultError>,
) -> Result<Added, VaultError> {
    let mut tmp = OsString::from(path);
    tmp.push(".tmp");
    let tmp = PathBuf::from(tmp);
    // With the lock, the file is looked at before anything is touched: refused, a `.tmp` stays too
    let checked = match locked_file.as_mut() {
        Some(file) => {
            let text = checked_text(file)?;
            // one left by a stop part-way (or a link put there) goes: the new file is made under it, never through it
            match fs::remove_file(&tmp) {
                Err(error) if error.kind() != ErrorKind::NotFound => return Err(failed(error)),
                _ => {}
            }
            Some(text)
        }
        None => None,
    };
    let file = create(&tmp).map_err(|error| match error.kind() {
        ErrorKind::AlreadyExists if locked_file.is_none() => VaultError::LeftoverFile,
        _ => failed(error),
    })?;
    let done = replace(path, &tmp, file, own, checked);
    if done.is_err() {
        // all the old keys may be in it
        match fs::remove_file(&tmp) {
            Ok(()) | Err(_) => {} // weakened: the first error is the one to tell
        }
    }
    done?;
    Ok(match sync(path) {
        Ok(()) => Added::Safely,
        Err(_) => Added::NotYetOnDisk, // weakened: the new key is in use; the caller is told what isn't done
    })
}

/// Write the new key file into `file`, which is `tmp`, and rename it over `path`
fn replace(
    path: &Path,
    tmp: &Path,
    mut file: File,
    own: &dyn Fn(&Path) -> io::Result<()>,
    checked: Option<Zeroizing<Vec<u8>>>,
) -> Result<(), VaultError> {
    // without the lock the file is read only now that the `.tmp` is ours: no key another rotation added is missed
    let text = match checked {
        Some(text) => text,
        None => checked_text(&mut open(path)?)?,
    };
    own(tmp).map_err(failed)?;

    let new = new_key()?;
    let lines = lines(&text, ends_in_python);
    let (comments, keys): (Vec<&[u8]>, Vec<&[u8]>) =
        lines.iter().partition(|line| is_comment(line));
    // room for every line and its end, so that growing it leaves no copy behind
    let mut written = Zeroizing::new(Vec::with_capacity(text.len() + new.len() + 2));
    for line in comments.into_iter().chain([new.as_bytes()]).chain(keys) {
        written.extend_from_slice(line);
        written.push(b'\n');
    }
    file.write_all(&written).map_err(failed)?;
    file.sync_all().map_err(failed)?;
    drop(file);
    fs::rename(tmp, path).map_err(failed)
}

/// The key file's text, refused unless it opens and `add_key` would keep its keys
fn checked_text(file: &mut File) -> Result<Zeroizing<Vec<u8>>, VaultError> {
    let text = read(file)?;
    Keyring::parse(&text)?;
    // Python's add_key splits lines at more bytes than its reader does: a key cut in two, or a comment's end made a key
    let as_read = lines(&text, |byte| matches!(byte, b'\n' | b'\r'));
    if key_ids(&as_read)? != key_ids(&lines(&text, ends_in_python))? {
        return Err(VaultError::KeyFileInvalid);
    }
    Ok(text)
}

/// Where Python's `splitlines` ends a line of ASCII
fn ends_in_python(byte: u8) -> bool {
    matches!(byte, b'\n' | b'\r' | 0x0b | 0x0c | 0x1c..=0x1e)
}

fn failed(error: io::Error) -> VaultError {
    VaultError::Io(error.kind())
}

/// A file that isn't there yet, to write
fn create(path: &Path) -> io::Result<File> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(MODE)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)
}

/// The key file opened to read: an ordinary file, or a link to one, as Docker's secrets and a person's own setup have
fn open(path: &Path) -> Result<File, VaultError> {
    match file::ordinary(path, OpenOptions::new().read(true), true) {
        Ok(Some(file)) => Ok(file),
        Err(error) if error.kind() == ErrorKind::NotFound => Err(VaultError::NoKeyFile),
        Ok(None) | Err(_) => Err(VaultError::KeyFileUnreadable), // weakened: the error's kind says no more
    }
}

/// Holds the file against others until it's closed; false where files can't be locked
fn locked(file: &File) -> bool {
    loop {
        match file.lock() {
            Ok(()) => return true,
            Err(error) if error.kind() == ErrorKind::Interrupted => {}
            Err(_) => return false, // weakened: a mount without locks, as Python takes any failure
        }
    }
}

/// The key file, and whether its lock is had. Locked, it's still the one at `path`: a rotation waited for has replaced
/// it. It's opened to write where that's allowed, as NFS locks a file against all others only then.
fn open_locked(path: &Path) -> Result<(File, bool), VaultError> {
    // bounded: a mount whose file numbers don't hold still must not keep this waiting for ever
    for _ in 0..1000 {
        let writable = file::ordinary(path, OpenOptions::new().read(true).write(true), true);
        let file = match writable {
            Ok(Some(file)) => file,
            _ => open(path)?,
        };
        if !locked(&file) {
            return Ok((file, false));
        }
        let held = file.metadata().map_err(failed)?;
        let there = fs::metadata(path);
        if there.is_ok_and(|there| (there.dev(), there.ino()) == (held.dev(), held.ino())) {
            return Ok((file, true));
        }
    }
    Err(VaultError::KeyFileUnreadable)
}

/// The whole file, in buffers that are cleared: a bigger one is made and the old one dropped, never grown in place
fn read(file: &mut File) -> Result<Zeroizing<Vec<u8>>, VaultError> {
    let unreadable = |_| VaultError::KeyFileUnreadable;
    let size = file.metadata().map_err(unreadable)?.len();
    // one more than it holds, so that its end is found without a bigger buffer
    let mut buffer = zeros(
        usize::try_from(size)
            .unwrap_or(usize::MAX)
            .saturating_add(1),
    )?;
    let mut filled = 0;
    loop {
        if filled == buffer.len() {
            let mut bigger = zeros(filled.saturating_mul(2))?;
            bigger.iter_mut().zip(&*buffer).for_each(|(to, &b)| *to = b);
            buffer = bigger;
        }
        match file.read(buffer.get_mut(filled..).unwrap_or_default()) {
            Ok(0) => break,
            Ok(count) => filled += count,
            Err(error) if error.kind() == ErrorKind::Interrupted => {}
            Err(_) => return Err(VaultError::KeyFileUnreadable), // weakened: the error's kind says no more
        }
    }
    buffer.truncate(filled);
    Ok(buffer)
}

fn zeros(length: usize) -> Result<Zeroizing<Vec<u8>>, VaultError> {
    let mut buffer = Zeroizing::new(Vec::new());
    buffer
        .try_reserve_exact(length)
        .map_err(|_| VaultError::KeyFileUnreadable)?;
    buffer.resize(length, 0);
    Ok(buffer)
}

/// A new key as the file holds one
fn new_key() -> Result<Zeroizing<String>, VaultError> {
    Ok(Zeroizing::new(base::encode(DataKey::new()?.bytes())))
}

fn is_comment(line: &[u8]) -> bool {
    line.starts_with(b"#")
}

/// The lines that aren't blank, as Python's `isspace` has it for ASCII
fn lines(text: &[u8], ends: impl Fn(u8) -> bool) -> Vec<&[u8]> {
    text.split(|&byte| ends(byte))
        .filter(|line| {
            !line
                .iter()
                .all(|byte| matches!(byte, 0x09..=0x0d | 0x1c..=0x20))
        })
        .collect()
}

/// The ids of the keys among these lines, in their order; refused if one of them isn't a key
fn key_ids(lines: &[&[u8]]) -> Result<Vec<KeyId>, VaultError> {
    lines
        .iter()
        .filter(|line| !is_comment(line))
        .map(|line| Ok(Keyring::parse(line)?.current().id()))
        .collect()
}

/// The folder `path` is in
fn folder(path: &Path) -> &Path {
    path.parent()
        .filter(|folder| !folder.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
}

/// The folder's record of `path` (a new name, or a rename into it) on disk too
fn folder_synced(path: &Path) -> io::Result<()> {
    File::open(folder(path)).and_then(|folder| folder.sync_all())
}

#[cfg(test)]
#[path = "../tests/unit/keyfile_sync.rs"]
mod sync_tests;
