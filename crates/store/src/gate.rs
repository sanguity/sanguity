//! The check at the door: whether a data folder is opened, with nothing in it written

use std::fmt;
use std::path::{Path, PathBuf};

use vault::key::Keyring;

use crate::error::Refusal;
use crate::lock::Lock;
use crate::schema::Version;

/// The repairs of 0.4.2's `server/ready.py`: the only names a refusal says
pub const REPAIRS: &[&str] = &[];

/// The sealed columns, `atrest.FIELDS`
pub const SEALED_COLUMNS: &[(&str, &str)] = &[];

/// What a folder that passes holds
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Look {
    /// No database yet
    New,
    Settled(Settled),
}

/// What 0.4.2 wrote down as it finished starting on the folder
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Settled {
    /// The version that wrote it
    pub by: Version,
    /// What the repairs left as it was, and how many
    pub left: Vec<(String, u64)>,
    /// Documents that have no hash yet
    pub documents_waiting: u64,
}

/// A folder that passed, with its lock held: the only way to a store
pub struct Passed {
    lock: Lock,
    folder: PathBuf,
    found: Look,
    restore_done: bool,
}

impl Passed {
    pub fn lock(&self) -> &Lock {
        &self.lock
    }

    /// The folder, with every link in its path followed
    pub fn folder(&self) -> &Path {
        &self.folder
    }

    pub fn found(&self) -> &Look {
        &self.found
    }

    /// A finished restore's note is there, to be tidied
    pub fn restore_done(&self) -> bool {
        self.restore_done
    }
}

impl fmt::Debug for Passed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Passed")
    }
}

/// Whether `folder` would be opened. Writes nothing
pub fn look(_folder: &Path, _keys: Option<&Keyring>) -> Result<Look, Refusal> {
    Err(Refusal::Busy)
}

/// Looks, takes the lock, looks again
pub fn enter(_folder: &Path, _keys: Option<&Keyring>) -> Result<Passed, Refusal> {
    Err(Refusal::Busy)
}
