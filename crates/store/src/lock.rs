//! Who has the data folder: `app.lock`, an empty file that is locked and never written.
//!
//! The Python app holds it shared for life, and its restore asks for it alone before it goes on. This program holds it
//! alone for as long as it has the folder open: a Python restore then says the app is running, and a Python start
//! waits at the lock.
//!
//! SQLite's locks on the database are the process's, and closing any other handle on `sanguity.db` or `-shm` drops
//! them. So a folder this process already holds or is looking at is refused to it, whether or not `app.lock` is still
//! there to say so, and nothing opens those files by hand while a connection is open.

use std::fmt;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, ErrorKind};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::Duration;

use crate::error::{Refusal, StoreError};
use crate::files;

const NAME: &str = "app.lock";
/// Whoever asks holds the lock for a moment: a Python restore alone, which looks like a Rust app, and one of this
/// program's own asking shared, which looks like the Python app. Either answer is asked again this many times, this far
/// apart, before it is believed
const AGAIN: u32 = 3;
const PAUSE: Duration = Duration::from_millis(100);

/// The folders this process holds or is looking at, by device and inode
static OURS: Mutex<Vec<(u64, u64)>> = Mutex::new(Vec::new());

fn ours() -> MutexGuard<'static, Vec<(u64, u64)>> {
    // nothing is done under it that could leave the list half changed
    OURS.lock().unwrap_or_else(PoisonError::into_inner)
}

/// This process's own hold on a folder, let go of as it is dropped
pub(crate) struct Claim((u64, u64));

impl Drop for Claim {
    fn drop(&mut self) {
        ours().retain(|held| *held != self.0);
    }
}

/// Claims `folder` for this process: refused as `Running` where it has it already, by whatever path
pub(crate) fn claim(folder: &Path) -> Result<Claim, Refusal> {
    let found = fs::metadata(folder).map_err(|_| Refusal::CannotWrite)?;
    let id = (found.dev(), found.ino());
    let mut held = ours();
    if held.contains(&id) {
        return Err(Refusal::Running);
    }
    held.push(id);
    Ok(Claim(id))
}

/// The folder's lock, held until it is dropped
pub struct Lock {
    // in this order: the file is let go of before the claim
    _file: File,
    claim: Claim,
}

impl Lock {
    /// Whether this is the lock of `folder`
    pub(crate) fn is_of(&self, folder: &Path) -> bool {
        fs::metadata(folder).is_ok_and(|found| self.claim.0 == (found.dev(), found.ino()))
    }
}

impl fmt::Debug for Lock {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Lock")
    }
}

/// Who holds the folder's lock
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Holder {
    Nobody,
    /// The Python app, or a restore of its own: it is held shared
    Python,
    /// The Rust app, or one of its commands: it is held alone
    Rust,
}

/// Who holds the lock of `folder`. Never makes the file
pub fn holder(folder: &Path) -> Result<Holder, StoreError> {
    let Some(file) = open(folder)? else {
        return Ok(Holder::Nobody);
    };
    // where it is got, it is let go of as the file is closed
    Ok(ask(&file, &mut pause)?.unwrap_or(Holder::Nobody))
}

/// Who holds the lock of `folder`, asked once and without waiting: a restore or a command that holds it for a moment
/// can be taken for what it looks like. For a command beside the app, which has asked [`holder`] before and asks again
/// before each thing it saves
pub(crate) fn holder_now(folder: &Path) -> Result<Holder, StoreError> {
    let Some(file) = open(folder)? else {
        return Ok(Holder::Nobody);
    };
    Ok(once(&file)?.unwrap_or(Holder::Nobody))
}

/// The lock, for the app, a restore, putting one back or resealing. The file is made where it isn't there: a caller
/// that may not write to a folder it would refuse asks the gate first
pub fn take(folder: &Path) -> Result<Lock, Refusal> {
    match existing(folder, claim(folder)?)? {
        Found::Locked(lock) => Ok(lock),
        Found::NoFile(claim) => make(folder, claim),
    }
}

/// Makes the lock file and takes it
pub(crate) fn make(folder: &Path, claim: Claim) -> Result<Lock, Refusal> {
    match files::new_private(&folder.join(NAME)) {
        Ok(_) | Err(StoreError::Io(ErrorKind::AlreadyExists)) => {}
        Err(_) => return Err(Refusal::CannotWrite),
    }
    // opened again as any other, so that two that made or found it ask the same way
    match existing(folder, claim)? {
        Found::Locked(lock) => Ok(lock),
        Found::NoFile(_) => Err(Refusal::CannotWrite),
    }
}

/// The lock for a command that may run beside the app: none where the Rust app has it. Such a command asks [`holder`]
/// again before each thing it writes
pub fn beside(folder: &Path) -> Result<Option<Lock>, Refusal> {
    match take(folder) {
        Ok(lock) => Ok(Some(lock)),
        Err(Refusal::Running) => Ok(None),
        Err(refusal) => Err(refusal),
    }
}

/// What [`existing`] found: the lock taken, or no file, which is left so
pub(crate) enum Found {
    Locked(Lock),
    NoFile(Claim),
}

/// Takes the lock of a folder that has the file
pub(crate) fn existing(folder: &Path, claim: Claim) -> Result<Found, Refusal> {
    let Some(file) = open(folder).map_err(|_| Refusal::CannotWrite)? else {
        return Ok(Found::NoFile(claim));
    };
    match ask(&file, &mut pause).map_err(|_| Refusal::CannotWrite)? {
        None | Some(Holder::Nobody) => Ok(Found::Locked(Lock { _file: file, claim })),
        Some(Holder::Python) => Err(Refusal::PythonRunning),
        Some(Holder::Rust) => Err(Refusal::Running),
    }
}

/// The lock file, if there is one. A link, a folder or a pipe in its place is refused, and a pipe is not waited for.
/// Opened to write as well, which a lock held alone needs on a network file system; nothing is written
fn open(folder: &Path) -> Result<Option<File>, StoreError> {
    let opened = OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(folder.join(NAME));
    let file = match opened {
        Ok(file) => file,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(Refusal::CannotWrite.into()),
    };
    if !file.metadata()?.is_file() {
        return Err(Refusal::CannotWrite.into());
    }
    Ok(Some(file))
}

fn pause() {
    thread::sleep(PAUSE);
}

/// Takes the lock alone on `file`, which then holds it (none), or says who has it
fn ask(file: &File, pause: &mut dyn FnMut()) -> io::Result<Option<Holder>> {
    let mut again = AGAIN;
    loop {
        let holder = once(file)?;
        if holder.is_none() || again == 0 {
            return Ok(holder);
        }
        again -= 1;
        pause();
    }
}

/// [`ask`], one time
fn once(file: &File) -> io::Result<Option<Holder>> {
    match file.try_lock() {
        Ok(()) => return Ok(None),
        Err(TryLockError::Error(error)) => return Err(error),
        Err(TryLockError::WouldBlock) => {}
    }
    // shared goes beside shared alone
    match file.try_lock_shared() {
        Ok(()) => {
            file.unlock()?;
            Ok(Some(Holder::Python))
        }
        Err(TryLockError::Error(error)) => Err(error),
        Err(TryLockError::WouldBlock) => Ok(Some(Holder::Rust)),
    }
}

#[cfg(test)]
#[path = "../tests/unit/lock_pause.rs"]
mod tests;
