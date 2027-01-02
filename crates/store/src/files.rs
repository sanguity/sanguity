//! Private files and folders: the one place that makes and removes them. What is made here is the app's own user's
//! alone from its first moment, and nothing here writes, reads or removes through a link that is the file or the folder
//! named. Links to folders on the way to it are followed, as 0.4.2 and the vault follow them.

use std::cell::OnceCell;
use std::ffi::{OsStr, OsString};
use std::fmt;
use std::fs::{self, DirBuilder, File, OpenOptions, Permissions, TryLockError};
use std::io::{self, ErrorKind, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::thread;
use std::time::{Duration, Instant};

use rustix::fd::{AsFd, BorrowedFd, OwnedFd};
use rustix::fs::{AtFlags, Dir, FileType, Mode, OFlags, Stat};
use vault::error::VaultError;
use vault::key::Keyring;
use vault::stream::{self, Sealer};

use crate::error::StoreError;
use crate::profiles;

/// How long is waited before a folder's lock is asked for again
const PAUSE: Duration = Duration::from_millis(20);

/// The most a journal photo can be: `JOURNAL_PHOTO_MAX_MB`'s highest
pub const MOST_PHOTO: u64 = 25 << 20;
/// The most an insurance card's photo can be, which takes a journal photo's limit
pub const MOST_CARD: u64 = MOST_PHOTO;
/// The most one file of an upload can be: `UPLOAD_MAX_FILE_MB`'s highest
pub const MOST_UPLOAD: u64 = 4096 << 20;
/// The most one import's watch summary is read at
pub const MOST_WATCH: u64 = 256 << 20;

/// Ends a test's process where a stop would leave things half done. Nothing outside tests and the `stops` feature
pub(crate) fn reached(_step: &str) {
    #[cfg(test)]
    {
        // taken out while it runs, so that what it calls can reach a step too
        if let Some(mut hook) = HOOK.take() {
            hook(_step);
            HOOK.set(Some(hook));
        }
    }
    #[cfg(any(test, feature = "stops"))]
    if std::env::var(STOP_AT).as_deref() == Ok(_step) {
        std::process::exit(STOPPED);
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

/// A file that is in a profile's own folder, by its full path with no link in it. Only [`Folder::file`] makes one
#[derive(Clone)]
pub struct ProfileFile {
    profile: i64,
    path: PathBuf,
}

impl ProfileFile {
    pub fn profile(&self) -> i64 {
        self.profile
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

impl fmt::Debug for ProfileFile {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("ProfileFile")
    }
}

impl Folder {
    /// The file at `path`, where it is one in the profile's folder once every link is followed
    pub fn file(&self, profile: i64, path: &Path) -> Option<ProfileFile> {
        // what can't be followed to its end is no file of the profile's
        let folder = fs::canonicalize(self.profile(profile)).ok()?; // weakened: as said
        let path = fs::canonicalize(path).ok()?; // weakened: as said
        let within = path.starts_with(folder) && path.is_file();
        within.then_some(ProfileFile { profile, path })
    }
}

impl fmt::Debug for Folder {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Folder")
    }
}

/// The system's own record of a file or folder: what a name below a [`Held`] folder leads to, a link as itself, or what
/// is open. Two are of one file where their two numbers, whose sizes differ from one system to another, are the same
#[derive(Clone, Copy)]
pub(crate) struct Found(Stat);

impl Found {
    pub(crate) fn same(&self, other: &Found) -> bool {
        (self.0.st_dev, self.0.st_ino) == (other.0.st_dev, other.0.st_ino)
    }

    /// Whether the two are on one file system
    pub(crate) fn beside(&self, other: &Found) -> bool {
        self.0.st_dev == other.0.st_dev
    }

    pub(crate) fn is_link(&self) -> bool {
        FileType::from_raw_mode(self.0.st_mode) == FileType::Symlink
    }

    pub(crate) fn is_file(&self) -> bool {
        FileType::from_raw_mode(self.0.st_mode) == FileType::RegularFile
    }

    pub(crate) fn is_folder(&self) -> bool {
        FileType::from_raw_mode(self.0.st_mode) == FileType::Directory
    }

    pub(crate) fn len(&self) -> u64 {
        u64::try_from(self.0.st_size).unwrap_or_default()
    }

    /// What changes when a file is written to, or another takes its place
    pub(crate) fn stamp(&self) -> [i128; 4] {
        [
            i128::from(self.0.st_ino),
            i128::from(self.0.st_size),
            i128::from(self.0.st_mtime),
            i128::from(self.0.st_mtime_nsec),
        ]
    }

    /// Seconds since 1970 at its last change
    pub(crate) fn modified(&self) -> i64 {
        self.0.st_mtime
    }
}

/// The file at `path`, through whatever links lead to it, without opening it
pub(crate) fn found_at(path: &Path) -> Option<Found> {
    rustix::fs::stat(path).ok().map(Found)
}

/// The file that is open
pub(crate) fn found_in(file: &File) -> io::Result<Found> {
    Ok(Found(rustix::fs::fstat(file)?))
}

/// How a folder below another is opened
const FOLDER: OFlags = OFlags::RDONLY
    .union(OFlags::DIRECTORY)
    .union(OFlags::CLOEXEC);

/// A folder held open. Every name below it is reached from the handle, a part at a time, and no link is followed:
/// what takes the folder's place, or a folder's in it, is not gone into. A name below is written with `/`
pub(crate) struct Held(OwnedFd);

impl Held {
    /// The folder at `path`, through whatever links lead to it
    pub(crate) fn open(path: &Path) -> io::Result<Held> {
        Ok(Held(rustix::fs::open(path, FOLDER, Mode::empty())?))
    }

    /// The folder itself, wherever its name leads by now
    pub(crate) fn itself(&self) -> io::Result<Found> {
        Ok(Found(rustix::fs::fstat(&self.0)?))
    }

    fn step(&self, name: &OsStr) -> io::Result<Held> {
        let flags = FOLDER | OFlags::NOFOLLOW;
        Ok(Held(rustix::fs::openat(
            &self.0,
            name,
            flags,
            Mode::empty(),
        )?))
    }

    /// The folder `below` this one; this one for an empty name
    pub(crate) fn folder(&self, below: &str) -> io::Result<Held> {
        let mut at = Held(self.0.try_clone()?);
        for part in below.split('/').filter(|part| !part.is_empty()) {
            at = at.step(OsStr::new(part))?;
        }
        Ok(at)
    }

    /// The folder at `path` from this one, or from the root, through whatever links lead to it
    pub(crate) fn through(&self, path: &Path) -> io::Result<Held> {
        Ok(Held(rustix::fs::openat(
            &self.0,
            path,
            FOLDER,
            Mode::empty(),
        )?))
    }

    /// [`Held::folder`] of names that need not be text
    pub(crate) fn beneath(&self, below: &Path) -> io::Result<Held> {
        let mut at = Held(self.0.try_clone()?);
        for part in below {
            at = at.step(part)?;
        }
        Ok(at)
    }

    /// What a name of this folder's leads to, a link as itself unless it is `followed`
    pub(crate) fn look(&self, name: &OsStr, followed: bool) -> io::Result<Found> {
        let flags = if followed {
            AtFlags::empty()
        } else {
            AtFlags::SYMLINK_NOFOLLOW
        };
        Ok(Found(rustix::fs::statat(&self.0, name, flags)?))
    }

    /// The handle, for what takes one
    pub(crate) fn handle(&self) -> BorrowedFd<'_> {
        self.0.as_fd()
    }

    /// The folder a name is in, and the name there
    fn reach<'n>(&self, below: &'n str) -> io::Result<(Held, &'n str)> {
        let (folder, name) = below.rsplit_once('/').unwrap_or(("", below));
        Ok((self.folder(folder)?, name))
    }

    /// What the name leads to, a link as itself
    pub(crate) fn found(&self, below: &str) -> io::Result<Found> {
        let (folder, name) = self.reach(below)?;
        let stat = rustix::fs::statat(&folder.0, name, AtFlags::SYMLINK_NOFOLLOW)?;
        Ok(Found(stat))
    }

    /// A file opened to be read; a pipe is not waited for
    pub(crate) fn file(&self, below: &str) -> io::Result<File> {
        let (folder, name) = self.reach(below)?;
        let flags = OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC;
        let file = rustix::fs::openat(&folder.0, name, flags, Mode::empty())?;
        Ok(File::from(file))
    }

    /// The folder `below` this one, made with those on the way to it where they aren't there, mode 700
    pub(crate) fn folder_made(&self, below: &str) -> io::Result<Held> {
        let mut at = self.folder("")?;
        for part in below.split('/').filter(|part| !part.is_empty()) {
            at = match at.step(OsStr::new(part)) {
                Err(error) if error.kind() == ErrorKind::NotFound => at.new_folder(part)?,
                found => found?,
            };
        }
        Ok(at)
    }

    /// Makes a file that isn't there, mode 600, open to write and read, and the folders to it, mode 700
    pub(crate) fn new_file(&self, below: &str) -> Result<File, StoreError> {
        let (folders, name) = below.rsplit_once('/').unwrap_or(("", below));
        let at = self.folder_made(folders)?;
        let flags =
            OFlags::RDWR | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW | OFlags::CLOEXEC;
        let mode = Mode::RUSR | Mode::WUSR;
        let file = rustix::fs::openat(&at.0, name, flags, mode).map_err(io::Error::from)?;
        reached("opened");
        // the umask may have taken from the owner too
        rustix::fs::fchmod(&file, mode).map_err(io::Error::from)?;
        Ok(File::from(file))
    }

    /// Makes a folder that isn't there, mode 700, and holds it. It is refused where what is opened holds something:
    /// it is not the one made
    pub(crate) fn new_folder(&self, name: &str) -> io::Result<Held> {
        rustix::fs::mkdirat(&self.0, name, Mode::RWXU)?;
        reached("made");
        let made = self.step(OsStr::new(name))?;
        if !made.entries()?.is_empty() {
            return Err(ErrorKind::DirectoryNotEmpty.into());
        }
        rustix::fs::fchmod(&made.0, Mode::RWXU)?;
        Ok(made)
    }

    /// Every name in the folder, and whether it is a folder itself (a link is not) or an ordinary file
    pub(crate) fn entries(&self) -> io::Result<Vec<(OsString, Entry)>> {
        let mut found = Vec::new();
        self.each(&mut |name, kind| found.push((name.to_owned(), kind)))?;
        Ok(found)
    }

    /// [`Held::entries`], each given to `take` as it is read
    pub(crate) fn each(&self, take: &mut dyn FnMut(&OsStr, Entry)) -> io::Result<()> {
        for entry in Dir::read_from(&self.0)? {
            let entry = entry?;
            let name = OsStr::from_bytes(entry.file_name().to_bytes());
            if name == "." || name == ".." {
                continue;
            }
            let kind = match entry.file_type() {
                // some file systems don't say it in the listing
                FileType::Unknown => {
                    match rustix::fs::statat(&self.0, name, AtFlags::SYMLINK_NOFOLLOW) {
                        Ok(stat) => FileType::from_raw_mode(stat.st_mode),
                        Err(error) if error == rustix::io::Errno::NOENT => continue,
                        Err(error) => return Err(error.into()),
                    }
                }
                kind => kind,
            };
            let kind = match kind {
                FileType::Directory => Entry::Folder,
                FileType::RegularFile => Entry::File,
                _ => Entry::Other,
            };
            take(name, kind);
        }
        Ok(())
    }

    /// Removes one file, or a link, of this folder's; done where there is none
    pub(crate) fn remove(&self, name: impl AsRef<OsStr>) -> Result<(), StoreError> {
        let removed = rustix::fs::unlinkat(&self.0, name.as_ref(), AtFlags::empty());
        gone(removed.map_err(io::Error::from))
    }

    /// Removes everything in the folder. No link is followed, and no folder deeper than the archive's names go
    pub(crate) fn empty(&self) -> Result<(), StoreError> {
        self.empty_to(REMOVED_DEEPEST)
    }

    fn empty_to(&self, deeper: u32) -> Result<(), StoreError> {
        for (name, kind) in self.entries()? {
            if kind == Entry::Folder {
                let deeper = deeper
                    .checked_sub(1)
                    .ok_or(StoreError::Io(ErrorKind::Other))?;
                let below = self.step(&name)?;
                below.empty_to(deeper)?;
                let removed = rustix::fs::unlinkat(&self.0, &name, AtFlags::REMOVEDIR);
                gone(removed.map_err(io::Error::from))?;
                reached("removing");
            } else {
                self.remove(&name)?;
            }
        }
        Ok(())
    }

    /// Removes a folder of this folder's and all in it. A link by that name is left
    pub(crate) fn remove_folder(&self, name: &str) -> Result<(), StoreError> {
        self.step(OsStr::new(name))?.empty()?;
        let removed = rustix::fs::unlinkat(&self.0, name, AtFlags::REMOVEDIR);
        gone(removed.map_err(io::Error::from))
    }

    /// Gives a file of this folder a second name, which is never one that is taken
    pub(crate) fn hard_link(&self, from: &str, to: &str) -> io::Result<()> {
        #[cfg(test)]
        if NO_LINKS.get() {
            return Err(ErrorKind::Unsupported.into());
        }
        Ok(rustix::fs::linkat(
            &self.0,
            from,
            &self.0,
            to,
            AtFlags::empty(),
        )?)
    }

    pub(crate) fn rename(&self, from: &str, to: &str) -> io::Result<()> {
        Ok(rustix::fs::renameat(&self.0, from, &self.0, to)?)
    }

    /// Gives a file of this folder a second name in another, which is never one that is taken
    pub(crate) fn link_into(&self, from: &str, to: &Held, name: &str) -> io::Result<()> {
        #[cfg(test)]
        if NO_LINKS.get() {
            return Err(ErrorKind::Unsupported.into());
        }
        Ok(rustix::fs::linkat(
            &self.0,
            from,
            &to.0,
            name,
            AtFlags::empty(),
        )?)
    }

    /// Moves a file of this folder into another, over a file of that name
    pub(crate) fn rename_into(&self, from: &str, to: &Held, name: &str) -> io::Result<()> {
        Ok(rustix::fs::renameat(&self.0, from, &to.0, name)?)
    }

    /// Writes a file of this folder anew, as [`write_private`] does
    pub(crate) fn write_private(&self, name: &str, bytes: &[u8]) -> Result<(), StoreError> {
        let mut random = unguessable()?;
        random.truncate(12);
        let temporary = format!("{name}.{random}.tmp");
        let mut file = self.new_file(&temporary)?;
        let written = (|| {
            file.write_all(bytes)?;
            file.sync_all()?;
            reached("noted");
            self.rename(&temporary, name)
        })();
        if let Err(error) = written {
            self.remove(&temporary)?;
            return Err(error.into());
        }
        self.sync();
        Ok(())
    }

    /// The folder made its owner's alone, mode 700
    pub(crate) fn make_private(&self) -> io::Result<()> {
        Ok(rustix::fs::fchmod(&self.0, Mode::RWXU)?)
    }

    /// Whether there is anything of that name, a link too
    pub(crate) fn has(&self, below: &str) -> io::Result<bool> {
        match self.found(below) {
            Ok(_) => Ok(true),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(false),
            Err(error) => Err(error),
        }
    }

    /// Removes what has that name, a folder with all in it; done where there is nothing
    pub(crate) fn clear(&self, name: &str) -> Result<(), StoreError> {
        match self.found(name) {
            Ok(found) if found.is_folder() => self.remove_folder(name),
            Ok(_) => self.remove(name),
            Err(error) => gone(Err(error)),
        }
    }

    /// Removes a folder of this folder's that holds nothing, and fails on any other
    pub(crate) fn remove_empty(&self, name: &str) -> io::Result<()> {
        Ok(rustix::fs::unlinkat(&self.0, name, AtFlags::REMOVEDIR)?)
    }

    /// Whether there is no file, link or anything else but folders in the folder, however deep
    pub(crate) fn bare(&self) -> io::Result<bool> {
        for (name, kind) in self.entries()? {
            if kind != Entry::Folder || !self.step(&name)?.bare()? {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// Copies a folder of this folder's, with all in it, to a new name in `to`, each file on disk: modes and times are
    /// kept, and a link is copied as a link
    pub(crate) fn copy_into(&self, name: &str, to: &Held, as_name: &str) -> Result<(), StoreError> {
        let (name, as_name) = (OsStr::new(name), OsStr::new(as_name));
        self.copy_to(name, to, as_name, REMOVED_DEEPEST)
    }

    fn copy_to(
        &self,
        name: &OsStr,
        to: &Held,
        as_name: &OsStr,
        deeper: u32,
    ) -> Result<(), StoreError> {
        let io = io::Error::from;
        let stat = rustix::fs::statat(&self.0, name, AtFlags::SYMLINK_NOFOLLOW).map_err(io)?;
        let mode = Mode::from_raw_mode(stat.st_mode);
        match FileType::from_raw_mode(stat.st_mode) {
            FileType::Directory => {
                let deeper = deeper
                    .checked_sub(1)
                    .ok_or(StoreError::Io(ErrorKind::Other))?;
                let from = self.step(name)?;
                rustix::fs::mkdirat(&to.0, as_name, Mode::RWXU).map_err(io)?;
                let into = to.step(as_name)?;
                for (name, _) in from.entries()? {
                    from.copy_to(&name, &into, &name, deeper)?;
                }
                rustix::fs::fchmod(&into.0, mode).map_err(io)?;
                let time = File::from(from.0).metadata()?.modified()?;
                let into = File::from(into.0);
                into.set_modified(time)?;
                into.sync_all()?;
            }
            FileType::RegularFile => {
                let flags = OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC;
                let from = rustix::fs::openat(&self.0, name, flags, Mode::empty()).map_err(io)?;
                let mut from = File::from(from);
                let flags = OFlags::WRONLY
                    | OFlags::CREATE
                    | OFlags::EXCL
                    | OFlags::NOFOLLOW
                    | OFlags::CLOEXEC;
                let owners = Mode::RUSR | Mode::WUSR;
                let into = rustix::fs::openat(&to.0, as_name, flags, owners).map_err(io)?;
                let mut into = File::from(into);
                io::copy(&mut from, &mut into)?;
                rustix::fs::fchmod(&into, mode).map_err(io)?;
                into.set_modified(from.metadata()?.modified()?)?;
                into.sync_all()?;
            }
            FileType::Symlink => {
                let leads = rustix::fs::readlinkat(&self.0, name, Vec::new()).map_err(io)?;
                rustix::fs::symlinkat(leads.as_c_str(), &to.0, as_name).map_err(io)?;
            }
            _ => return Err(StoreError::Io(ErrorKind::Unsupported)),
        }
        Ok(())
    }

    /// The bytes that can still be written on the folder's file system, where the system tells it
    pub(crate) fn room(&self) -> Option<u64> {
        let told = rustix::fs::fstatvfs(&self.0).ok()?;
        told.f_bavail.checked_mul(told.f_frsize)
    }

    /// Everything in the folder on its way to the disk: each file, then each folder's record of its names. An error for
    /// what is neither a file nor a folder, and where one can't be. On Apple's systems the drive may still have it in
    /// its cache, which the `sync_all` of a file written after this empties: asked for each file, it would take long.
    ///
    /// It opens and closes every file: never call it for a folder whose database a connection has
    pub(crate) fn sync_each(&self) -> Result<(), StoreError> {
        self.sync_to(REMOVED_DEEPEST)
    }

    fn sync_to(&self, deeper: u32) -> Result<(), StoreError> {
        for (name, kind) in self.entries()? {
            let name = name
                .to_str()
                .ok_or(StoreError::Io(ErrorKind::InvalidData))?;
            match kind {
                Entry::Folder => {
                    let deeper = deeper
                        .checked_sub(1)
                        .ok_or(StoreError::Io(ErrorKind::Other))?;
                    self.step(OsStr::new(name))?.sync_to(deeper)?;
                }
                Entry::File => rustix::fs::fsync(self.file(name)?).map_err(io::Error::from)?,
                Entry::Other => return Err(StoreError::Io(ErrorKind::InvalidData)),
            }
        }
        match rustix::fs::fsync(&self.0).map_err(io::Error::from) {
            // a file system that keeps no such record of a folder
            Err(error) if error.kind() == ErrorKind::InvalidInput => Ok(()),
            synced => Ok(synced?),
        }
    }

    /// The folder taken for its caller alone, until what is given is dropped: `Busy` where another has it for over
    /// `wait`. By `flock` on the folder itself, so that no file is made for it
    pub(crate) fn alone(&self, wait: Duration) -> Result<File, StoreError> {
        // opened anew: a handle's copy would share its lock
        let own = File::from(
            rustix::fs::openat(&self.0, ".", FOLDER, Mode::empty()).map_err(io::Error::from)?,
        );
        let until = Instant::now() + wait;
        loop {
            match own.try_lock() {
                Ok(()) => return Ok(own),
                Err(TryLockError::Error(error)) => return Err(error.into()),
                Err(TryLockError::WouldBlock) if Instant::now() >= until => {
                    return Err(StoreError::Busy);
                }
                Err(TryLockError::WouldBlock) => thread::sleep(PAUSE),
            }
        }
    }

    /// The folder's record of the names in it on disk; no failure where it can't be, as [`sync_folder_of`]
    pub(crate) fn sync(&self) {
        // `sync_all` asks the drive itself where `fsync` doesn't, as on Apple's systems
        self.0
            .try_clone()
            .and_then(|folder| File::from(folder).sync_all())
            .ok(); // weakened: the file is in place whether or not the folder syncs
    }
}

/// What a name in a folder is
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Entry {
    Folder,
    File,
    Other,
}

/// The most folders in one another that are removed: more than any name in a backup has
const REMOVED_DEEPEST: u32 = 96;

/// A new folder of the app's own, held open for its whole life and removed with all in it as it is dropped
pub(crate) struct Work<'a> {
    parent: &'a Held,
    name: String,
    pub(crate) held: Held,
    /// For SQLite, which takes a path
    path: PathBuf,
}

impl<'a> Work<'a> {
    /// A folder under `parent`, which is at `at`, named `prefix` and 16 characters nobody can guess
    pub(crate) fn make(parent: &'a Held, at: &Path, prefix: &str) -> Result<Work<'a>, StoreError> {
        let name = format!("{prefix}{}", unguessable()?);
        let held = parent.new_folder(&name)?;
        let path = at.join(&name);
        Ok(Work {
            parent,
            name,
            held,
            path,
        })
    }

    /// The path to a name in the folder, which leads there only while the folder is in its place
    pub(crate) fn path(&self, name: &str) -> PathBuf {
        self.path.join(name)
    }

    /// Whether the path to `name` leads to the file that is open, the one below the folder
    pub(crate) fn has(&self, name: &str, file: &File) -> bool {
        leads_to(&self.held, name, &self.path(name), file)
    }
}

/// Whether `path` leads to the file that is open, and so does `name` below the folder held
pub(crate) fn leads_to(held: &Held, name: &str, path: &Path, file: &File) -> bool {
    let Ok(open) = found_in(file) else {
        return false;
    };
    let below = held.found(name);
    below.is_ok_and(|below| below.same(&open))
        && found_at(path).is_some_and(|found| found.same(&open))
}

impl Drop for Work<'_> {
    fn drop(&mut self) {
        // weakened: the next start clears what stays
        self.held.empty().ok();
        let removed = rustix::fs::unlinkat(&self.parent.0, &self.name, AtFlags::REMOVEDIR);
        removed.ok();
    }
}

/// 16 characters nobody can guess, for a name
pub(crate) fn unguessable() -> Result<String, StoreError> {
    let mut random = [0; 8];
    getrandom::fill(&mut random).map_err(|_| VaultError::NoRandom)?;
    Ok(random.iter().map(|byte| format!("{byte:02x}")).collect())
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

/// Makes the folder `path`, mode 700, in a folder that is there: nothing above it is made. A folder already there by that
/// name is left as it is
pub fn make_folder(path: &Path) -> Result<(), StoreError> {
    match DirBuilder::new().mode(0o700).create(path) {
        Ok(()) => {
            fs::set_permissions(path, Permissions::from_mode(0o700))?;
            sync_folder_of(path);
            Ok(())
        }
        Err(error) if error.kind() == ErrorKind::AlreadyExists => {
            match fs::symlink_metadata(path)?.is_dir() {
                true => Ok(()),
                false => Err(error.into()),
            }
        }
        Err(error) => Err(error.into()),
    }
}

/// Gives the file `from` the name `to`, and writes its folder's record of that to disk
pub fn rename_synced(from: &Path, to: &Path) -> Result<(), StoreError> {
    fs::rename(from, to)?;
    sync_folder_of(to);
    Ok(())
}

/// What `path` holds on disk. It opens and closes the file: never call it for a database a connection has
pub(crate) fn sync(path: &Path) -> io::Result<()> {
    File::open(path)?.sync_all()
}

/// Everything any program has written on its way to the disk: what a restore wrote, before anything says it is there
pub(crate) fn everything_on_disk() {
    rustix::fs::sync();
    reached("on_disk");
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

/// Seals `bytes` whole, as `crypto.write_file` does, and puts them at `path`.
///
/// For use inside a [`Store::write`](crate::open::Store::write), under which the row that names the file is saved: a
/// resealing ([`crate::reseal`]) leaves a new file alone only where it is written so
pub fn write_sealed(path: &Path, ring: &Keyring, bytes: &[u8]) -> Result<(), StoreError> {
    Ok(stream::write_file(path, ring, bytes)?)
}

/// Puts at `path` a sealed stream of what `fill` writes. Where `fill` fails, `path` is as it was.
///
/// For use inside a [`Store::write`](crate::open::Store::write), as [`write_sealed`]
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

/// Removes one file, or a link: never a folder. From outside the crate, [`crate::tx::Write::remove_after`] alone
pub(crate) fn remove(path: &Path) -> Result<(), StoreError> {
    gone(fs::remove_file(path))
}

/// Removes a folder and all in it, or a file or a link. No link is followed
pub(crate) fn remove_tree(path: &Path) -> Result<(), StoreError> {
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
fn walk(top: &Path, mut seen: impl FnMut(&Path, &fs::Metadata)) {
    let mut left = vec![top.to_path_buf()];
    while let Some(folder) = left.pop() {
        let Ok(entries) = fs::read_dir(&folder) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if let Ok(found) = fs::symlink_metadata(&path) {
                seen(&path, &found);
                if found.is_dir() {
                    left.push(path);
                }
            }
        }
    }
}

/// What a run reaches everything from, held for the whole of it: the data folder, the database's files as they are at
/// the run's start, and each top folder from when it is first listed
pub(crate) struct Roots {
    data: Held,
    /// The data folder's path
    at: PathBuf,
    database: Vec<Found>,
    /// `profiles/` and the build folder, each with the path it was opened by
    tops: [OnceCell<(Rc<Held>, PathBuf)>; 2],
}

impl Roots {
    pub(crate) fn open(folder: &Folder) -> io::Result<Roots> {
        let data = Held::open(folder.data())?;
        Ok(Roots {
            database: database(&data),
            data,
            at: folder.data().to_path_buf(),
            tops: Default::default(),
        })
    }

    /// The database's files, by the numbers of the run's start and those of now
    fn database(&self) -> Vec<Found> {
        let mut all = database(&self.data);
        all.extend_from_slice(&self.database);
        all
    }

    fn is_database(&self, found: &Found) -> bool {
        self.database().iter().any(|own| own.same(found))
    }

    /// Whether the name in `held` is one of the database's own files, asked without opening it
    pub(crate) fn names_database(&self, held: &Held, name: &OsStr) -> bool {
        held.look(name, false)
            .is_ok_and(|found| self.is_database(&found))
    }

    /// Whether the file that is open is to be left open: it is the database's, or the system won't say what it is
    pub(crate) fn keeps_open(&self, file: &File) -> bool {
        !found_in(file).is_ok_and(|found| !self.is_database(&found))
    }

    /// The top folder at `at`, opened once: from the data folder held where it is below it, through whatever links lead
    /// to it then. One that can't be opened is tried again at the next listing
    fn top(&self, which: usize, at: &Path) -> io::Result<Rc<Held>> {
        let slot = self.tops.get(which).ok_or(ErrorKind::InvalidInput)?;
        if let Some((held, _)) = slot.get() {
            return Ok(Rc::clone(held));
        }
        let held = match at.strip_prefix(&self.at) {
            // an empty path opens nothing. Not a copy of the handle, which would share its place in the listing
            Ok(below) if below.as_os_str().is_empty() => self.data.through(Path::new(".")),
            Ok(below) => self.data.through(below),
            Err(_) => Held::open(at),
        }?;
        let (held, _) = slot.get_or_init(|| (Rc::new(held), at.to_path_buf()));
        Ok(Rc::clone(held))
    }

    /// The paths of the top folders held that lead elsewhere by now, so that what is there was never listed. Where
    /// there is nothing at a path, nothing there is unlisted. Asked of the paths, which opens nothing
    pub(crate) fn replaced(&self) -> impl Iterator<Item = &Path> {
        let held = self.tops.iter().filter_map(OnceCell::get);
        held.filter_map(|(held, at)| {
            let now = found_at(at)?;
            let same = held.itself().is_ok_and(|held| held.same(&now));
            (!same).then_some(at.as_path())
        })
    }
}

/// [`walk`] of a folder held, every folder below it reached from the handle and no link gone into. `seen` is given
/// the folder an entry is in and the entry's path below the top; `missed` each folder that can't be listed all of and
/// each entry that can't be looked at. What is gone meanwhile is neither. `at` is the top's path
fn walk_held(
    top: &Held,
    at: &Path,
    mut seen: impl FnMut(&Held, &Path, &Found),
    mut missed: impl FnMut(&Path),
) {
    let mut left = vec![PathBuf::new()];
    while let Some(below) = left.pop() {
        // the top's own path takes no `/` after it
        let path: PathBuf = at.components().chain(below.components()).collect();
        reached(&format!("walk {}", path.display()));
        let opened = top.beneath(&below).and_then(|folder| {
            // read through a copy of the handle: opening it again would ask for a right to enter it too
            let mut entries = Dir::new(folder.0.try_clone()?)?;
            // the top is listed anew each time, from the same handle
            entries.rewind();
            Ok((folder, entries))
        });
        let (folder, entries) = match opened {
            Ok(opened) => opened,
            Err(error) => {
                if error.kind() != ErrorKind::NotFound {
                    missed(&path);
                }
                continue;
            }
        };
        let mut names = Vec::new();
        for entry in entries {
            let Ok(entry) = entry else {
                missed(&path);
                break;
            };
            let name = OsStr::from_bytes(entry.file_name().to_bytes());
            if name != "." && name != ".." {
                names.push(name.to_owned());
            }
        }
        reached(&format!("walked {}", path.display()));
        for name in names {
            let entry = below.join(&name);
            match folder.look(&name, false) {
                Ok(found) => {
                    seen(&folder, &entry, &found);
                    if found.is_folder() {
                        left.push(entry);
                    }
                }
                Err(error) if error.kind() == ErrorKind::NotFound => {}
                Err(_) => missed(&at.join(&entry)),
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
pub(crate) fn keep_private(folder: &Folder) -> u64 {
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

/// Whether a backup leaves out the file `name`, its path below the data folder: a temporary of the app's own, being
/// written or left by a stop, as [`clear_temporaries`] takes them. A file of the person's own may end in `.tmp`, in
/// `build/` and a profile's `imported/`, and is taken. 0.4.2 leaves out every `.tmp` (`backup._data_files`)
pub fn left_out_of_backups(name: &str) -> bool {
    let mut parts = name.split('/');
    let app_names = match parts.next() {
        Some("build") => false,
        // only a profile's folder, directly under profiles/, is written in by the app
        Some("profiles") => {
            if !parts.next().is_some_and(profiles::is_a_profiles) {
                return false;
            }
            parts.next() != Some("imported")
        }
        _ => true,
    };
    let file = name.rsplit('/').next().unwrap_or_default();
    is_leftover(OsStr::new(file), app_names)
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
pub(crate) fn clear_temporaries(folder: &Folder) -> u64 {
    let build = clear(&folder.data().join("build"), |_| false);
    profiles::folders(folder.data())
        .iter()
        .map(|profile| clear(profile, |below| !below.starts_with("imported")))
        .fold(build, |all, more| all + more)
}

/// One file of the app's own folders
pub(crate) struct AppFile {
    /// The top folder as it was listed, held
    top: Rc<Held>,
    /// Its path below the top
    below: PathBuf,
    /// Where it was listed, which names it: it is reached through [`AppFile::folder`]
    pub(crate) path: PathBuf,
    /// Of the setup build
    pub(crate) build: bool,
    /// Of a profile's watch data
    pub(crate) watch: bool,
    /// A link to a file, which is not followed
    pub(crate) link: bool,
    /// [`passed_over`]
    pub(crate) passed: bool,
}

impl AppFile {
    pub(crate) fn name(&self) -> &OsStr {
        self.below.file_name().unwrap_or_default()
    }

    /// The folder it is in, reached from the top as it was listed, through no link
    pub(crate) fn folder(&self) -> io::Result<Held> {
        self.top
            .beneath(self.below.parent().unwrap_or(Path::new("")))
    }

    /// Whether `held` is still the folder at the file's place. Asked of the path, which opens nothing and asks no right
    /// to read the folder
    pub(crate) fn still_in(&self, held: &Held) -> bool {
        let now = self.path.parent().and_then(found_at);
        now.is_some_and(|now| held.itself().is_ok_and(|held| held.same(&now)))
    }
}

/// What [`app_files`] found
#[derive(Default)]
pub(crate) struct Listed {
    pub(crate) files: Vec<AppFile>,
    /// What may hold files and was not gone through: a folder or an entry that can't be listed or looked at, and a link
    /// to a folder, which is not followed
    pub(crate) missed: Vec<PathBuf>,
}

fn database(data: &Held) -> Vec<Found> {
    ["sanguity.db", "sanguity.db-wal", "sanguity.db-shm"]
        .iter()
        .filter_map(|name| data.found(name).ok())
        .collect()
}

/// Whether a file at `below`, its path below `profiles/` or the build folder, is one that 0.4.2 passes over: its name
/// ends in `.tmp`, or a folder on the way to it starts with `.deleting-`
pub(crate) fn passed_over(below: &Path) -> bool {
    let name = below.file_name().unwrap_or_default();
    let mut folders = below.components();
    folders.next_back();
    name.as_encoded_bytes().ends_with(b".tmp")
        || folders.any(|part| {
            let name = part.as_os_str().as_encoded_bytes();
            name.starts_with(b".deleting-")
        })
}

/// Every file the app wrote that holds records (`atrest._files`): those of `profiles/` and of the setup build at
/// `build`, but the temporary ones the app's own stopped writes leave and the database's own files under whatever name
pub(crate) fn app_files(roots: &Roots, folder: &Folder, build: &Path) -> Listed {
    let database = roots.database();
    let mut listed = Listed::default();
    let tops = [folder.data().join("profiles"), build.to_path_buf()];
    for (which, at) in tops.into_iter().enumerate() {
        let build = which == 1;
        let Listed { files, missed } = &mut listed;
        let top = match roots.top(which, &at) {
            Ok(top) => top,
            Err(error) => {
                if error.kind() != ErrorKind::NotFound {
                    missed.push(at);
                }
                continue;
            }
        };
        let mut linked = Vec::new();
        walk_held(
            &top,
            &at,
            |held, below, found| {
                let Some(name) = below.file_name() else {
                    return;
                };
                let path = at.join(below);
                let link = found.is_link();
                if link && held.look(name, true).is_ok_and(|found| found.is_folder()) {
                    linked.push(path);
                    return;
                }
                if !(link || found.is_file()) || database.iter().any(|own| own.same(found)) {
                    return;
                }
                let mut parts = below.components();
                let profile = parts.next().map(|part| part.as_os_str().as_encoded_bytes());
                let inside = parts.next().map(|part| part.as_os_str().as_encoded_bytes());
                // where the app alone names the files (as in `clear_temporaries`)
                let app_names = !build && inside != Some(b"imported");
                if is_leftover(name, app_names) {
                    return;
                }
                let passed = passed_over(below);
                // a profile's folder, under its own name or the one it has while its deletion is saved
                let numbered = profile.is_some_and(|name| {
                    let digits = name.strip_prefix(b".deleting-").unwrap_or(name);
                    digits.iter().all(u8::is_ascii_digit)
                });
                files.push(AppFile {
                    top: Rc::clone(&top),
                    below: below.to_path_buf(),
                    path,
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
#[cfg(any(test, feature = "stops"))]
pub(crate) const STOP_AT: &str = "STORE_STOP_AT";
#[cfg(any(test, feature = "stops"))]
pub(crate) const STOPPED: i32 = 9;

#[cfg(test)]
#[path = "../tests/unit/file_stops.rs"]
mod stops;

#[cfg(test)]
#[path = "../tests/unit/files_private.rs"]
mod private;
