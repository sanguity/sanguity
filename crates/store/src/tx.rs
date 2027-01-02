//! Reading and writing: each in one transaction, on a connection of its own

use std::cell::{Cell, RefCell};
use std::fmt;
use std::ops::Deref;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;
use std::sync::{Condvar, Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use rusqlite::{Connection, OptionalExtension, ffi};
use vault::key::Keyring;

use crate::error::{Refusal, StoreError};
use crate::files::{self, Folder};
use crate::gate;
use crate::lock;
use crate::open::{DATABASE, Store, app_has, which};
use crate::profiles::{self, Aside};
use crate::rows::ProfileId;

thread_local! {
    /// The pools this thread has a connection of
    static HELD: RefCell<Vec<usize>> = const { RefCell::new(Vec::new()) };
}

/// Connections that are lent out one at a time
pub(crate) struct Pool {
    slots: Vec<Mutex<Connection>>,
    /// Which of them nobody has
    free: Mutex<Vec<usize>>,
    back: Condvar,
}

/// A connection, the borrower's own until this is dropped
pub(crate) struct Lent<'a> {
    // in this order: the connection is let go of before its place is given back
    pub(crate) db: MutexGuard<'a, Connection>,
    _place: Place<'a>,
}

struct Place<'a> {
    pool: &'a Pool,
    slot: usize,
}

impl Drop for Place<'_> {
    fn drop(&mut self) {
        let id = self.pool.id();
        HELD.with_borrow_mut(|held| {
            if let Some(at) = held.iter().position(|&one| one == id) {
                held.swap_remove(at);
            }
        });
        unpoisoned(self.pool.free.lock()).push(self.slot);
        self.pool.back.notify_one();
    }
}

/// Nothing under these locks can be left half changed by a panic: a transaction is rolled back before its connection
/// is given back
fn unpoisoned<T>(locked: Result<T, PoisonError<T>>) -> T {
    locked.unwrap_or_else(PoisonError::into_inner)
}

impl Pool {
    pub(crate) fn new(connections: Vec<Connection>) -> Self {
        Self {
            free: Mutex::new((0..connections.len()).collect()),
            slots: connections.into_iter().map(Mutex::new).collect(),
            back: Condvar::new(),
        }
    }

    fn id(&self) -> usize {
        std::ptr::from_ref(self).addr()
    }

    /// A connection, waiting up to `wait` for one to be free. Where none is and this thread has one of them, it would
    /// wait for itself: `Busy` at once
    pub(crate) fn take(&self, wait: Duration) -> Result<Lent<'_>, StoreError> {
        let id = self.id();
        let mut free = unpoisoned(self.free.lock());
        if free.is_empty() && !HELD.with_borrow(|held| held.contains(&id)) {
            free = self
                .back
                .wait_timeout_while(free, wait, |free| free.is_empty())
                .unwrap_or_else(PoisonError::into_inner)
                .0;
        }
        let slot = free.pop().ok_or(StoreError::Busy)?;
        drop(free);
        HELD.with_borrow_mut(|held| held.push(id));
        let place = Place { pool: self, slot };
        let db = self.slots.get(slot).ok_or(StoreError::Busy)?;
        Ok(Lent {
            db: unpoisoned(db.lock()),
            _place: place,
        })
    }
}

/// What is read, all of one moment
pub struct Read<'a> {
    pub(crate) db: &'a Connection,
    pub(crate) keys: &'a Keyring,
    /// The store is a phone's
    pub(crate) phone: bool,
}

/// What is written, saved all together or not at all
pub struct Write<'a> {
    read: Read<'a>,
    /// None for a write on a copy, which moves no folder
    folder: Option<&'a Folder>,
    later: &'a Later,
    /// The connection's count of changed rows as the transaction began
    before: u64,
}

impl<'a> Deref for Write<'a> {
    type Target = Read<'a>;

    fn deref(&self) -> &Read<'a> {
        &self.read
    }
}

/// What waits for a write to be saved
#[derive(Default)]
struct Later {
    hooks: RefCell<Vec<Box<dyn FnOnce() + Send>>>,
    /// The profiles whose folders are to go, each with its folder moved aside, which a copy's write has none of
    asides: RefCell<Vec<(i64, Option<Aside>)>>,
    /// Nothing of the write is to be saved
    spoilt: Cell<bool>,
    /// The steps still owed, each by its name
    owed: RefCell<Vec<&'static str>>,
}

/// A write transaction. Dropped before it is committed, as on an error or a panic, the folders it moved are put back
/// while the write lock is still held, and then it is rolled back
struct Unsaved<'a> {
    db: &'a Connection,
    later: &'a Later,
}

impl Drop for Unsaved<'_> {
    fn drop(&mut self) {
        self.later.asides.take().clear();
        if !self.db.is_autocommit() {
            // where this fails the next BEGIN on the connection does, and says so
            self.db.execute_batch("ROLLBACK").ok(); // weakened: as above
        }
    }
}

/// A read transaction, ended as it is dropped
struct Snapshot<'a>(&'a Connection);

impl Drop for Snapshot<'_> {
    fn drop(&mut self) {
        // nothing was written, and where this fails the next BEGIN says so
        self.0.execute_batch("ROLLBACK").ok(); // weakened: as above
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
        write!(
            f,
            "Saved {{ changed: {}, hook_failed: {} }}",
            self.changed, self.hook_failed
        )
    }
}

impl Later {
    /// Refuses a write that is not to be saved: one made so, or one still owed a step
    fn fit_to_save(&self) -> Result<(), StoreError> {
        if self.spoilt.get() || !self.owed.borrow().is_empty() {
            let code = ffi::SQLITE_ABORT;
            return Err(StoreError::Sql { code });
        }
        Ok(())
    }

    /// Runs what waited for the write to be saved
    fn saved<T>(&self, value: T, changed: bool) -> Saved<T> {
        let mut hook_failed = false;
        for hook in self.hooks.take() {
            // what was written is saved whatever a closure does: the others still run, and the caller is told. Nothing
            // of the panic goes on
            hook_failed |= catch_unwind(AssertUnwindSafe(hook)).is_err();
        }
        Saved {
            value,
            changed,
            hook_failed,
        }
    }
}

/// Runs `f` in one write transaction on `db`, `may` asked first under the write lock, and `still` then and again before
/// it is saved. Says whether a row changed
fn transaction<T, E: From<StoreError>>(
    read: Read<'_>,
    folder: &Folder,
    later: &Later,
    still: impl Fn() -> Result<(), StoreError>,
    may: impl FnOnce(&Write<'_>) -> Result<(), E>,
    f: impl FnOnce(&Write<'_>) -> Result<T, E>,
) -> Result<(T, bool), E> {
    let db = read.db;
    db.execute_batch("BEGIN IMMEDIATE")
        .map_err(StoreError::from)?;
    let _unsaved = Unsaved { db, later };
    still()?;
    let before = db.total_changes();
    let write = Write {
        read,
        folder: Some(folder),
        later,
        before,
    };
    may(&write)?;
    let value = f(&write)?;
    write.moved_folders_have_no_row()?;
    still()?;
    later.fit_to_save()?;
    db.execute_batch("COMMIT").map_err(StoreError::from)?;
    // saved: each folder goes while this thread still has the writer
    for aside in later
        .asides
        .take()
        .into_iter()
        .filter_map(|(_, aside)| aside)
    {
        aside.committed();
    }
    Ok((value, db.total_changes() != before))
}

/// [`Store::write`] on a copy of the database ([`crate::open::Copy`]), rolled back whatever `f` did: nothing of the data
/// folder is moved, and what was to run once it was saved never does
pub(crate) fn thrown_away<T, E: From<StoreError>>(
    read: Read<'_>,
    may: impl FnOnce(&Read<'_>) -> Result<(), E>,
    f: impl FnOnce(&Write<'_>) -> Result<T, E>,
) -> Result<T, E> {
    let db = read.db;
    db.execute_batch("BEGIN IMMEDIATE")
        .map_err(StoreError::from)?;
    let later = Later::default();
    let _unsaved = Unsaved { db, later: &later };
    let write = Write {
        read,
        folder: None,
        later: &later,
        before: db.total_changes(),
    };
    may(&write)?;
    let value = f(&write)?;
    // a transaction SQLite has ended by itself tried nothing
    write.db()?;
    write.moved_folders_have_no_row()?;
    later.fit_to_save()?;
    Ok(value)
}

/// [`Store::write`] on a connection that is the caller's alone, under the folder's lock: a restore's last write
pub(crate) fn write_alone<T, E: From<StoreError>>(
    db: &Connection,
    keys: &Keyring,
    folder: &Folder,
    f: impl FnOnce(&Write<'_>) -> Result<T, E>,
) -> Result<Saved<T>, E> {
    let later = Later::default();
    // a server's alone: a phone's restore swaps the folder
    let phone = false;
    let read = Read { db, keys, phone };
    let (value, changed) = transaction(read, folder, &later, || Ok(()), |_| Ok(()), f)?;
    Ok(later.saved(value, changed))
}

impl Store {
    /// Runs `f` on one snapshot of the database, taken as it first reads. It holds a connection and the snapshot for as
    /// long as `f` runs, and the `-wal` can't be emptied past it. A write inside a read waits for the writer: where that
    /// one waits for a reader in turn, as on a phone with its single one, the two wait for each other until one is
    /// `Busy`. `Busy` where no connection came free in time, at once where this thread's own reads hold them all
    pub fn read<T, E: From<StoreError>>(
        &self,
        f: impl FnOnce(&Read<'_>) -> Result<T, E>,
    ) -> Result<T, E> {
        let lent = self.readers.take(self.wait)?;
        lent.db.execute_batch("BEGIN").map_err(StoreError::from)?;
        let _snapshot = Snapshot(&lent.db);
        f(&Read {
            db: &lent.db,
            keys: &self.keys,
            phone: self.phone,
        })
    }

    /// Runs `f` in one write transaction: what it writes is saved together once it returns `Ok`, and none of it
    /// otherwise. `may` is asked first, under the write lock, so that what let a request in is asked again where
    /// nothing else can change it. `Busy` where another write, of this program or another, went on for longer than is
    /// waited: at once from inside a write
    pub fn write<T, E: From<StoreError>>(
        &self,
        may: impl FnOnce(&Read<'_>) -> Result<(), E>,
        f: impl FnOnce(&Write<'_>) -> Result<T, E>,
    ) -> Result<Saved<T>, E> {
        let later = Later::default();
        let (value, changed) = {
            let lent = self.writer.take(self.wait)?;
            let still = || self.still_beside();
            let may = |write: &Write<'_>| {
                self.still_the_key(write.read.db)?;
                may(write)
            };
            let read = Read {
                db: &lent.db,
                keys: &self.keys,
                phone: self.phone,
            };
            transaction(read, &self.folder, &later, still, may, f)?
        };
        // the writer is free again: what runs now may write
        Ok(later.saved(value, changed))
    }

    /// The sweep of a start (`profiles.sweep`), in a transaction of its own
    /// Says whether it removed nothing because the table of profiles is not whole
    pub(crate) fn sweep(&self, may_remove: bool) -> Result<bool, StoreError> {
        let saved = self.write(
            |_| Ok(()),
            |write| {
                let swept = profiles::sweep(write.db()?, &self.folder, may_remove)?;
                let held_back = swept.held_back;
                write.after_commit(move || {
                    swept.committed();
                });
                Ok::<_, StoreError>(held_back)
            },
        )?;
        Ok(saved.value)
    }

    /// For a command beside the app, asked under the write lock: its keys still open what the data is sealed with, so
    /// that nothing is sealed with one the app has moved on from
    pub(crate) fn still_the_key(&self, db: &Connection) -> Result<(), StoreError> {
        if self.beside.is_some() {
            gate::key(db, self.folder.data(), Some(&self.keys))?;
        }
        Ok(())
    }

    /// For a command beside the app, asked under the write lock and before it saves: the app still has the folder, no
    /// restore is under way, and the database is the file that was opened
    pub(crate) fn still_beside(&self) -> Result<(), StoreError> {
        let Some(opened) = self.beside else {
            return Ok(());
        };
        let data = self.folder.data();
        app_has(lock::holder_now(data)?)?;
        gate::note(data)?;
        if which(&data.join(DATABASE)) != Some(opened) {
            return Err(Refusal::Busy.into());
        }
        Ok(())
    }
}

impl Read<'_> {
    /// Whether the store is a phone's, where a row that can't be read is no reason to refuse what it doesn't ask for
    pub fn of_a_phone(&self) -> bool {
        self.phone
    }
}

impl<'a> Write<'a> {
    /// The connection, while the transaction is under way. SQLite ends one by itself on a full disk or a failed write:
    /// what came after would be saved on its own, so nothing comes after
    pub(crate) fn db(&self) -> Result<&'a Connection, StoreError> {
        if self.read.db.is_autocommit() {
            return Err(StoreError::Sql {
                code: ffi::SQLITE_ABORT,
            });
        }
        Ok(self.read.db)
    }

    /// Whether this transaction has changed no row yet: what it reads is what is saved
    pub fn untouched(&self) -> bool {
        self.read.db.total_changes() == self.before
    }

    /// Makes this write one that is not saved, whatever is returned from it: for a step of an act that failed part way
    pub fn spoil(&self) {
        self.later.spoilt.set(true);
    }

    /// Says that something is still owed of this write, named by `what`: until it is [`Write::paid`] the write is not
    /// saved, whatever is returned from it. For an act of several steps whose last may not be left out
    pub fn owe(&self, what: &'static str) {
        self.later.owed.borrow_mut().push(what);
    }

    /// What was owed under `what` is done, once for each time it was owed
    pub fn paid(&self, what: &'static str) {
        let mut owed = self.later.owed.borrow_mut();
        if let Some(at) = owed.iter().position(|&one| one == what) {
            owed.swap_remove(at);
        }
    }

    /// `f` runs once what is being written is saved, and never otherwise. It may write. Where it panics the others
    /// still run, and [`Saved::hook_failed`] says so
    pub fn after_commit(&self, f: impl FnOnce() + Send + 'static) {
        self.later.hooks.borrow_mut().push(Box::new(f));
    }

    /// Removes the file at `path` once what is being written is saved, and never otherwise: a file goes after the rows
    /// that name it. One that can't be removed stays, in nobody's way
    pub fn remove_after(&self, path: impl Into<PathBuf>) {
        let path = path.into();
        self.after_commit(move || {
            files::remove(&path).ok(); // weakened: the row is saved; the file that stays is in nobody's way
        });
    }

    /// Says that a profile's records have changed, so that nothing kept of them from before is served: its
    /// `records_rev`, raised by one and returned. An error where there is no such profile
    pub fn bump(&self, profile: ProfileId) -> Result<i64, StoreError> {
        let raised = self
            .db()?
            .query_row(
                "UPDATE profiles SET records_rev = records_rev + 1 WHERE id = ?1 RETURNING records_rev",
                [profile.0],
                |row| row.get::<_, rusqlite::types::Value>(0),
            )
            .optional()?;
        match raised {
            Some(rusqlite::types::Value::Integer(rev)) => Ok(rev),
            Some(_) => Err(StoreError::Body {
                table: "profiles",
                column: "records_rev",
            }),
            None => Err(StoreError::Sql {
                code: ffi::SQLITE_NOTFOUND,
            }),
        }
    }

    /// Moves a profile's folder aside, in the write that deletes its rows: it is removed once that is saved, and put
    /// back where it isn't. A write that leaves the profile's row is refused, its folder put back
    pub fn delete_profile_folder(&self, profile: ProfileId) -> Result<(), StoreError> {
        let ProfileId(profile) = profile;
        let db = self.db()?;
        let aside = self
            .folder
            .map(|folder| profiles::delete_profile_folder(db, folder, profile))
            .transpose()?;
        self.later.asides.borrow_mut().push((profile, aside));
        Ok(())
    }

    fn moved_folders_have_no_row(&self) -> Result<(), StoreError> {
        for (profile, _) in self.later.asides.borrow().iter() {
            let kept: bool = self.db()?.query_row(
                "SELECT EXISTS(SELECT 1 FROM profiles NOT INDEXED WHERE id = ?1)",
                [profile],
                |row| row.get(0),
            )?;
            if kept {
                return Err(StoreError::Constraint);
            }
        }
        Ok(())
    }
}

#[cfg(test)]
#[path = "../tests/unit/store_tx.rs"]
mod tests;
