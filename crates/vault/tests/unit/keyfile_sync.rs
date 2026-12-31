//! The key file where a sync fails, through the private functions that take the sync

use std::cell::RefCell;
use std::fs::{self, File};
use std::io::{self, ErrorKind};
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use super::{Added, add, add_synced, add_to, load, make, make_synced};
use crate::error::VaultError;

struct Folder(PathBuf);

impl Folder {
    fn new(name: &str) -> io::Result<Self> {
        let path = std::env::temp_dir().join(format!("keyfile-sync-{}-{name}", std::process::id()));
        fs::create_dir(&path)?;
        Ok(Self(path))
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
        let made = make_synced(&path, &nobody, &sync);
        assert_eq!(made, Err(VaultError::Io(ErrorKind::StorageFull)));
        assert_eq!(waiting.recv_timeout(Duration::from_secs(20)), Ok(0));
        held.take().unwrap().join().unwrap().unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"");
        // the next start makes a new one
        assert_eq!(make(&path, &nobody), Ok(true));
        assert!(load(&path).is_ok());
        fs::remove_file(&path).unwrap();
    }
}

#[test]
fn a_new_key_whose_folder_cannot_be_synced_is_said_and_kept() {
    let folder = Folder::new("add").unwrap();
    let path = folder.0.join("data_key");
    assert_eq!(make(&path, &nobody), Ok(true));
    let old = load(&path).unwrap().current().id();
    let fails = |_: &Path| refused();
    for locked in [true, false] {
        let before = load(&path).unwrap().current().id();
        let added = if locked {
            add_synced(&path, &nobody, &fails)
        } else {
            add_to(&path, &nobody, None, &fails)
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
    assert_eq!(make(&path, &nobody), Ok(true));
    let old = load(&path).unwrap().current().id();
    let seen = RefCell::new(None);
    let sync = |at: &Path| {
        *seen.borrow_mut() = Some((at.to_path_buf(), load(at).map(|ring| ring.current().id())));
        Ok(())
    };
    assert_eq!(add_synced(&path, &nobody, &sync), Ok(Added::Safely));
    let (at, current) = seen.take().unwrap();
    assert_eq!(at, path);
    assert_ne!(current, Ok(old));
}
