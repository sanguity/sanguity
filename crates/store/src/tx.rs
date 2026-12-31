//! Reading and writing: each in one transaction, on a connection of its own

use std::fmt;
use std::marker::PhantomData;
use std::ops::Deref;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use rusqlite::{Connection, ffi};

use crate::error::StoreError;
use crate::open::Store;

/// Connections that are lent out one at a time
pub(crate) struct Pool {
    slots: Vec<Mutex<Connection>>,
}

/// A connection, the borrower's own until this is dropped
pub(crate) struct Lent<'a> {
    pub(crate) db: MutexGuard<'a, Connection>,
}

impl Pool {
    /// A connection, waiting up to `wait` for one to be free
    pub(crate) fn take(&self, wait: Duration) -> Result<Lent<'_>, StoreError> {
        let _ = (&self.slots, wait);
        Err(not_yet())
    }
}

/// What is read, all of one moment
pub struct Read<'a> {
    pub(crate) db: &'a Connection,
}

/// What is written, saved all together or not at all
pub struct Write<'a> {
    read: Read<'a>,
}

impl<'a> Deref for Write<'a> {
    type Target = Read<'a>;

    fn deref(&self) -> &Read<'a> {
        &self.read
    }
}

/// What a write gave back, and whether it changed a row
pub struct Saved<T> {
    pub value: T,
    pub changed: bool,
    /// An `after_commit` closure panicked. What was written is saved all the same
    pub hook_failed: bool,
}

impl<T> fmt::Debug for Saved<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Saved {{ changed: {} }}", self.changed)
    }
}

/// Every way a stub fails
fn not_yet() -> StoreError {
    StoreError::Sql {
        code: ffi::SQLITE_ERROR,
    }
}

impl Store {
    /// Runs `f` on one snapshot
    pub fn read<T, E: From<StoreError>>(
        &self,
        f: impl FnOnce(&Read<'_>) -> Result<T, E>,
    ) -> Result<T, E> {
        drop(f);
        Err(not_yet().into())
    }

    /// Runs `f` in one write transaction, `may` asked first under the write lock
    pub fn write<T, E: From<StoreError>>(
        &self,
        may: impl FnOnce(&Read<'_>) -> Result<(), E>,
        f: impl FnOnce(&Write<'_>) -> Result<T, E>,
    ) -> Result<Saved<T>, E> {
        drop((may, f, PhantomData::<T>));
        Err(not_yet().into())
    }
}

impl Write<'_> {
    /// `f` runs once what is being written is saved, and never otherwise
    pub fn after_commit(&self, f: impl FnOnce() + Send + 'static) {
        drop(f);
    }

    /// Says that a profile's records have changed
    pub fn bump(&self, profile: i64) -> Result<i64, StoreError> {
        let _ = profile;
        Err(not_yet())
    }

    /// Moves a profile's folder aside, to go once its rows are deleted and that is saved
    pub fn delete_profile_folder(&self, profile: i64) -> Result<(), StoreError> {
        let _ = profile;
        Err(not_yet())
    }
}

#[cfg(test)]
#[path = "../tests/unit/store_tx.rs"]
mod tests;
