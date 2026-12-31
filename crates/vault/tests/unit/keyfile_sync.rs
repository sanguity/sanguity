//! The key file where a sync fails, where it can't be locked and where a new key's id is taken, through the private
//! functions that take each of these

use std::cell::{Cell, RefCell};
use std::fs::{self, File, TryLockError};
use std::io::{self, ErrorKind};
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::sync::{Barrier, mpsc};
use std::thread;
use std::time::Duration;

use super::{Added, Made, add, add_to, folder_synced, load, locked, make, new_key};
use super::{WAIT, Wait, add_synced, load_synced, make_synced, waited};
use crate::base;
use crate::error::VaultError;
use crate::key::KeyId;
use zeroize::Zeroizing;

struct Folder(PathBuf);

impl Folder {
    fn new(name: &str) -> io::Result<Self> {
        let path = std::env::temp_dir().join(format!("keyfile-sync-{}-{name}", std::process::id()));
        fs::create_dir(&path)?;
        Ok(Self(path))
    }

    fn at(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).ok(); // weakened: a test's own folder
    }
}

fn nobody(_: &Path) -> io::Result<()> {
    Ok(())
}

fn refused() -> io::Result<()> {
    Err(ErrorKind::StorageFull.into())
}

/// The file is emptied before its lock is given up: one waiting for the lock finds nothing
#[test]
fn a_new_file_that_cannot_be_synced_is_left_empty() {
    let folder = Folder::new("make").unwrap();
    let path = folder.0.join("data_key");
    for before in [None, Some("")] {
        if let Some(text) = before {
            fs::write(&path, text).unwrap();
        }
        let (found, waiting) = mpsc::channel();
        let held = RefCell::new(None);
        let sync = |_: &File| {
            let waiter = File::open(&path)?;
            let found = found.clone();
            *held.borrow_mut() = Some(thread::spawn(move || {
                waiter.lock()?;
                found
                    .send(waiter.metadata()?.len())
                    .map_err(io::Error::other)
            }));
            refused()
        };
        let made = make_synced(&path, &nobody, &sync, &folder_synced, &locked, WAIT);
        assert_eq!(made, Err(VaultError::Io(ErrorKind::StorageFull)));
        assert_eq!(waiting.recv_timeout(Duration::from_secs(20)), Ok(0));
        held.take().unwrap().join().unwrap().unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"");
        // the next start makes a new one
        assert_eq!(make(&path, &nobody), Ok(Made::New(Added::Safely)));
        assert!(load(&path).is_ok());
        fs::remove_file(&path).unwrap();
    }
}

#[test]
fn a_new_key_whose_folder_cannot_be_synced_is_said_and_kept() {
    let folder = Folder::new("add").unwrap();
    let path = folder.0.join("data_key");
    assert_eq!(make(&path, &nobody), Ok(Made::New(Added::Safely)));
    let old = load(&path).unwrap().current().id();
    let fails = |_: &Path| refused();
    for locked in [true, false] {
        let before = load(&path).unwrap().current().id();
        let added = if locked {
            add_synced(&path, &nobody, &fails, &new_key, WAIT)
        } else {
            add_to(&path, &nobody, None, &fails, &new_key)
        };
        assert_eq!(added, Ok(Added::NotYetOnDisk), "locked: {locked}");
        let now = load(&path).unwrap();
        assert_ne!(now.current().id(), before);
        assert!(now.get(old).next().is_some());
        assert!(!folder.0.join("data_key.tmp").exists());
    }
    assert_eq!(add(&path, &nobody), Ok(Added::Safely));
}

/// The folder synced is the one the key file is in, after the rename
#[test]
fn the_folder_is_synced_after_the_rename() {
    let folder = Folder::new("after").unwrap();
    let path = folder.0.join("data_key");
    assert_eq!(make(&path, &nobody), Ok(Made::New(Added::Safely)));
    let old = load(&path).unwrap().current().id();
    let seen = RefCell::new(None);
    let sync = |at: &Path| {
        *seen.borrow_mut() = Some((at.to_path_buf(), load(at).map(|ring| ring.current().id())));
        Ok(())
    };
    assert_eq!(
        add_synced(&path, &nobody, &sync, &new_key, WAIT),
        Ok(Added::Safely)
    );
    let (at, current) = seen.take().unwrap();
    assert_eq!(at, path);
    assert_ne!(current, Ok(old));
}

/// [`add`] where the key file can't be locked
fn add_unlocked(path: &Path, own: &dyn Fn(&Path) -> io::Result<()>) -> Result<Added, VaultError> {
    add_to(path, own, None, &folder_synced, &new_key)
}

/// A line of a key file, of 32 bytes counted up from `from`
fn line(from: u8) -> String {
    let bytes: Vec<u8> = (from..).take(32).collect();
    base::encode(&bytes)
}

fn key_lines(path: &Path) -> Vec<String> {
    let text = fs::read_to_string(path).unwrap_or_default();
    text.split_terminator('\n')
        .filter(|line| !line.starts_with('#'))
        .map(str::to_owned)
        .collect()
}

/// Without the lock a `.tmp` may be another rotation's, half written: it's never removed
#[test]
fn add_without_the_lock_leaves_a_tmp_that_is_there() {
    let folder = Folder::new("moved-0").unwrap();
    let (path, tmp) = (folder.at("data_key"), folder.at("data_key.tmp"));
    let old = format!("{}\n", line(0));
    fs::write(&path, &old).unwrap();
    for held in ["", "another's half"] {
        fs::write(&tmp, held).unwrap();
        let error = add_unlocked(&path, &nobody).unwrap_err();
        assert_eq!(error, VaultError::LeftoverFile);
        assert_eq!(fs::read_to_string(&tmp).unwrap(), held);
        assert_eq!(fs::read_to_string(&path).unwrap(), old);
        let said = format!("{error} {error:?}");
        assert!(
            !said.contains("AAEC") && !said.contains("keyfile-test"),
            "{said}"
        );
    }
    fs::remove_file(&tmp).unwrap();
    symlink(folder.at("elsewhere"), &tmp).unwrap();
    assert_eq!(add_unlocked(&path, &nobody), Err(VaultError::LeftoverFile));
    assert!(fs::symlink_metadata(&tmp).unwrap().is_symlink() && !folder.at("elsewhere").exists());

    fs::remove_file(&tmp).unwrap();
    assert_eq!(add_unlocked(&path, &nobody), Ok(Added::Safely));
    assert_eq!(key_lines(&path).len(), 2);
    assert!(!tmp.exists());

    // refused for what the file holds: its own .tmp goes
    fs::write(&path, "not a key\n").unwrap();
    assert_eq!(
        add_unlocked(&path, &nobody),
        Err(VaultError::KeyFileInvalid)
    );
    assert!(!tmp.exists());
    assert_eq!(
        add_unlocked(&folder.at("none"), &nobody),
        Err(VaultError::NoKeyFile)
    );
    assert!(!folder.at("none.tmp").exists());
}

/// Each that says it added a key has: the `.tmp` is made before the file is read
#[test]
fn adds_without_the_lock_lose_no_key() {
    let folder = Folder::new("moved-1").unwrap();
    let path = folder.at("data_key");
    fs::write(&path, format!("{}\n", line(0))).unwrap();
    let ready = Barrier::new(8);
    let ends: Vec<_> = thread::scope(|scope| {
        let adders: Vec<_> = (0..8)
            .map(|_| {
                scope.spawn(|| {
                    ready.wait();
                    (0..20)
                        .map(|_| add_unlocked(&path, &nobody))
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        adders.into_iter().flat_map(|a| a.join().unwrap()).collect()
    });
    let added = ends.iter().filter(|end| **end == Ok(Added::Safely)).count();
    assert!(added > 0);
    assert!(
        ends.iter()
            .all(|end| matches!(end, Ok(Added::Safely) | Err(VaultError::LeftoverFile)))
    );
    assert_eq!(key_lines(&path).len(), 1 + added);
}

/// The key that is the number `n` in 32 bytes, as a line
fn numbered(n: u32) -> String {
    let mut bytes = [0; 32];
    bytes[28..].copy_from_slice(&n.to_be_bytes());
    base::encode(&bytes)
}

fn ids(path: &Path) -> Vec<KeyId> {
    load(path).unwrap().keys().map(|key| key.id()).collect()
}

/// The first two numbered keys drawn share an id, and the file holds the first of them
#[test]
fn a_new_key_is_drawn_again_where_its_id_is_in_the_file() {
    let folder = Folder::new("draw").unwrap();
    let path = folder.0.join("data_key");
    let old = format!("{}\n", numbered(50_323));
    fs::write(&path, &old).unwrap();
    for locked in [true, false] {
        fs::write(&path, &old).unwrap();
        let drawn = RefCell::new(vec![numbered(7), numbered(54_260), numbered(50_323)]);
        let draw = || Ok(Zeroizing::new(drawn.borrow_mut().pop().unwrap()));
        let added = if locked {
            add_synced(&path, &nobody, &folder_synced, &draw, WAIT)
        } else {
            add_to(&path, &nobody, None, &folder_synced, &draw)
        };
        assert_eq!(added, Ok(Added::Safely));
        assert_eq!(key_lines(&path), [numbered(7), numbered(50_323)]);
        assert!(drawn.borrow().is_empty());
        assert_eq!(ids(&path).len(), 2);
    }
    // nothing but taken ids: refused, and the file as it was
    fs::write(&path, &old).unwrap();
    let draw = || Ok(Zeroizing::new(numbered(54_260)));
    let added = add_synced(&path, &nobody, &folder_synced, &draw, WAIT);
    assert_eq!(added, Err(VaultError::NoRandom));
    assert_eq!(fs::read_to_string(&path).unwrap(), old);
    assert!(!folder.0.join("data_key.tmp").exists());
}

/// Without a lock an empty file is another start's to fill, so none is left
#[test]
fn a_new_file_that_cannot_be_synced_without_a_lock_is_removed() {
    let folder = Folder::new("unlocked").unwrap();
    let path = folder.0.join("data_key");
    let made = make_synced(
        &path,
        &nobody,
        &|_| refused(),
        &folder_synced,
        &|_, _| Ok(false),
        WAIT,
    );
    assert_eq!(made, Err(VaultError::Io(ErrorKind::StorageFull)));
    assert!(!path.exists());
    assert_eq!(make(&path, &nobody), Ok(Made::New(Added::Safely)));
}

#[test]
fn a_new_file_whose_folder_cannot_be_synced_is_said() {
    let folder = Folder::new("folder").unwrap();
    let path = folder.0.join("data_key");
    let made = make_synced(
        &path,
        &nobody,
        &File::sync_all,
        &|_| refused(),
        &locked,
        WAIT,
    );
    assert_eq!(made, Ok(Made::New(Added::NotYetOnDisk)));
    assert!(load(&path).is_ok());
}

/// What `make` keeps is synced; a file system that has nothing to sync is no failure
#[test]
fn a_file_that_is_kept_is_synced() {
    let folder = Folder::new("kept").unwrap();
    let path = folder.0.join("data_key");
    let text = format!("{}\n", line(0));
    fs::write(&path, &text).unwrap();
    let synced = RefCell::new(0);
    let sync = |_: &File| {
        *synced.borrow_mut() += 1;
        Ok(())
    };
    let made = make_synced(&path, &nobody, &sync, &folder_synced, &locked, WAIT);
    assert_eq!((made, *synced.borrow()), (Ok(Made::Kept), 1));
    let failing = |kind: ErrorKind| {
        make_synced(
            &path,
            &nobody,
            &move |_| Err(kind.into()),
            &folder_synced,
            &locked,
            WAIT,
        )
    };
    let full = ErrorKind::StorageFull;
    assert_eq!(failing(full), Err(VaultError::Io(full)));
    let read_only = ErrorKind::ReadOnlyFilesystem;
    assert_eq!(failing(read_only), Err(VaultError::Io(read_only)));
    for kind in [
        ErrorKind::PermissionDenied,
        ErrorKind::InvalidInput,
        ErrorKind::Unsupported,
    ] {
        assert_eq!(failing(kind), Ok(Made::Kept), "{kind}");
    }
    assert_eq!(fs::read_to_string(&path).unwrap(), text);
}

/// What `load` read is synced before its keys are given
#[test]
fn a_file_that_is_loaded_is_synced() {
    let folder = Folder::new("loaded").unwrap();
    let path = folder.at("data_key");
    fs::write(&path, format!("{}\n", line(0))).unwrap();
    let synced = RefCell::new(0);
    let sync = |_: &File| {
        *synced.borrow_mut() += 1;
        Ok(())
    };
    assert!(load_synced(&path, &sync, WAIT).is_ok());
    assert_eq!(*synced.borrow(), 1);
    let failing =
        |kind: ErrorKind| load_synced(&path, &move |_| Err(kind.into()), WAIT).map(|_| ());
    for kind in [ErrorKind::StorageFull, ErrorKind::ReadOnlyFilesystem] {
        assert_eq!(failing(kind), Err(VaultError::Io(kind)));
    }
    for kind in [
        ErrorKind::PermissionDenied,
        ErrorKind::InvalidInput,
        ErrorKind::Unsupported,
    ] {
        assert_eq!(failing(kind), Ok(()), "{kind}");
    }
}

#[test]
fn a_new_file_that_cannot_be_given_to_its_reader_is_empty_or_gone() {
    let folder = Folder::new("own").unwrap();
    let path = folder.at("data_key");
    let own = |_: &Path| refused();
    let full = Err(VaultError::Io(ErrorKind::StorageFull));
    let unlocked = |_: &File, _: Wait| Ok(false);
    let made = make_synced(
        &path,
        &own,
        &File::sync_all,
        &folder_synced,
        &unlocked,
        WAIT,
    );
    assert_eq!(made, full);
    assert!(!path.exists());
    let made = make_synced(&path, &own, &File::sync_all, &folder_synced, &locked, WAIT);
    assert_eq!(made, full);
    assert_eq!(fs::read(&path).unwrap(), b"");
}

/// A lock held past the limit ends each call, and leaves the file as it was
#[test]
fn a_lock_held_past_the_limit_is_said() {
    let folder = Folder::new("limit").unwrap();
    let path = folder.at("data_key");
    let short = Wait {
        pause: Duration::from_millis(5),
        tries: 3,
    };
    for text in [String::new(), format!("{}\n", line(0))] {
        fs::write(&path, &text).unwrap();
        let held = File::open(&path).unwrap();
        held.lock().unwrap();
        let loaded = load_synced(&path, &File::sync_all, short).map(|_| ());
        assert_eq!(loaded, Err(VaultError::Held));
        let made = make_synced(
            &path,
            &nobody,
            &File::sync_all,
            &folder_synced,
            &locked,
            short,
        );
        assert_eq!(made, Err(VaultError::Held));
        let added = add_synced(&path, &nobody, &folder_synced, &new_key, short);
        assert_eq!(added, Err(VaultError::Held));
        assert_eq!(fs::read_to_string(&path).unwrap(), text);
    }
}

/// What a lock that another process holds may answer
fn refusal() -> Result<(), TryLockError> {
    Err(TryLockError::Error(ErrorKind::PermissionDenied.into()))
}

/// What `waited` gives, and how often it tried, for a lock that answers as `answers` says, one after another
fn tried(answers: impl Fn(u32) -> Result<(), TryLockError>) -> (Result<bool, VaultError>, u32) {
    let calls = Cell::new(0);
    let lock = || {
        calls.set(calls.get() + 1);
        answers(calls.get())
    };
    let mut left = 3;
    let held = waited(lock, Duration::from_millis(1), &mut left);
    (held, calls.get())
}

/// A lock refused for want of permission is tried again as a held one is
#[test]
fn a_lock_refused_is_waited_for() {
    let given = |call| if call < 3 { refusal() } else { Ok(()) };
    assert_eq!(tried(given), (Ok(true), 3));
    // refused to the end: a mount without locks
    assert_eq!(tried(|_| refusal()), (Ok(false), 4));
    let held = tried(|_| Err(TryLockError::WouldBlock));
    assert_eq!(held, (Err(VaultError::Held), 4));
    // the last answer says which
    let busy = |call| match call {
        4 => Err(TryLockError::WouldBlock),
        _ => refusal(),
    };
    assert_eq!(tried(busy), (Err(VaultError::Held), 4));
    let other = |_| Err(TryLockError::Error(ErrorKind::Unsupported.into()));
    assert_eq!(tried(other), (Ok(false), 1));
}

/// The one that made the file is refused its lock while another start holds it: it waits, and keeps that one's key
#[test]
fn two_makers_end_with_one_key_where_a_held_lock_is_refused() {
    let folder = Folder::new("refused").unwrap();
    let path = folder.at("data_key");
    let (held, holding) = mpsc::channel();
    let (go, going) = mpsc::channel::<()>();
    let other = RefCell::new(None);
    let parts = RefCell::new(Some((held, going)));
    let lock = |file: &File, wait: Wait| {
        let (held, going) = parts.borrow_mut().take().unwrap();
        let at = path.clone();
        *other.borrow_mut() = Some(thread::spawn(move || {
            let own = |_: &Path| {
                held.send(()).map_err(io::Error::other)?;
                going
                    .recv_timeout(Duration::from_secs(20))
                    .map_err(io::Error::other)
            };
            make(&at, &own)
        }));
        holding.recv_timeout(Duration::from_secs(20)).unwrap();
        let mut left = wait.tries;
        let emulated = || match file.try_lock() {
            Err(TryLockError::WouldBlock) => {
                go.send(()).ok(); // weakened: only the first is waited for
                refusal()
            }
            ended => ended,
        };
        waited(emulated, wait.pause, &mut left)
    };
    let made = make_synced(&path, &nobody, &File::sync_all, &folder_synced, &lock, WAIT);
    let other = other.take().unwrap().join().unwrap();
    assert_eq!(
        (made, other),
        (Ok(Made::Kept), Ok(Made::New(Added::Safely)))
    );
    let text = fs::read_to_string(&path).unwrap();
    let keys = text.lines().filter(|line| !line.starts_with('#')).count();
    assert_eq!(keys, 1);
}
