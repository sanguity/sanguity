//! A phone's restore put in place of what is there, by names beside the data folder: `.restoring`, what came out of a
//! backup, which is whole once `ready.json` is in it; `.replaced`, the person's own from before, kept until the restored
//! data has opened; `.discarded`, what is being deleted. Each step is one rename, on the disk before the next, so that a
//! stop leaves the one or the other under its own name.

use std::io::{ErrorKind, Read as _};
use std::path::PathBuf;
use std::time::Duration;

use pycompat::json::{self, Object, Value};
use rusqlite::Connection;
use vault::key::Keyring;

use crate::error::{Refusal, StoreError};
use crate::files::{Folder, Held, reached, unguessable};
use crate::gate;
use crate::lock::{self, Found};
use crate::open::{self, DATABASE, Store, quiet};
use crate::phone::mend::Mended;
use crate::phone::sound::{Unsound, can_be_written, holds, known};
use crate::phone::{SPACED, parsed};
use crate::tx::Read;

const RESTORING: &str = ".restoring";
const REPLACED: &str = ".replaced";
const DISCARDED: &str = ".discarded";
/// In a restored folder until it has opened: the ids of the keys it opens with, the current one's first
const READY: &str = "ready.json";
/// The most that is read of it: 64 keys come to under 1 KB
const MOST_READY: u64 = 1 << 13;
/// How long is waited for another that is moving the folders
const WAIT: Duration = Duration::from_secs(5);

/// What [`swap`] left as the data folder
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Swapped {
    /// What was there, or a new empty one
    AsItWas,
    /// The restore that was waiting. What it replaced is kept until [`opened`]
    Restored,
    /// The person's own from before a restore that can't be opened with these keys
    PutBack,
}

/// The data folder's place, held by the folder it is in, with the names beside it
struct Site {
    parent: Held,
    data: Folder,
    name: String,
}

impl Site {
    fn of(folder: &Folder) -> Result<Site, StoreError> {
        const NO_PLACE: StoreError = StoreError::Io(ErrorKind::InvalidInput);
        let name = folder.data().file_name().and_then(|name| name.to_str());
        let name = name.ok_or(NO_PLACE)?.to_owned();
        let parent = folder.data().parent().ok_or(NO_PLACE)?.canonicalize()?;
        Ok(Site {
            data: Folder::new(parent.join(&name)),
            parent: Held::open(&parent)?,
            name,
        })
    }

    /// The name of the folder with this end, the data folder's own for none
    fn named(&self, end: &str) -> String {
        format!("{}{end}", self.name)
    }

    fn path(&self, end: &str) -> PathBuf {
        let mut path = self.data.data().as_os_str().to_owned();
        path.push(end);
        path.into()
    }

    /// Whether the folder is there. Anything else by its name is an error, a link among them: it isn't the app's
    fn has(&self, end: &str) -> Result<bool, StoreError> {
        match self.parent.found(&self.named(end)) {
            Ok(found) if found.is_folder() => Ok(true),
            Ok(_) => Err(StoreError::Io(ErrorKind::NotADirectory)),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(false),
            Err(error) => Err(error.into()),
        }
    }

    /// Runs `f` with the names this process's alone, and the lock of each folder that is there and has one: no store is
    /// open on any of them, here or in another process
    fn alone<T, E: From<StoreError>>(&self, f: impl FnOnce() -> Result<T, E>) -> Result<T, E> {
        let _alone = self.parent.alone(WAIT)?;
        let mut held: Vec<Found> = Vec::new();
        for end in ["", RESTORING, REPLACED] {
            if self.has(end)? {
                let path = self.path(end);
                let lock = lock::claim(&path).and_then(|claim| lock::existing(&path, claim));
                held.push(lock.map_err(StoreError::from)?);
            }
        }
        f()
    }

    /// One folder given another's name, which nothing has, and that on the disk
    fn rename(&self, from: &str, to: &str, step: &str) -> Result<(), StoreError> {
        // a rename goes over a folder that is empty
        if self.has(to)? {
            return Err(StoreError::Io(ErrorKind::AlreadyExists));
        }
        self.parent.rename(&self.named(from), &self.named(to))?;
        self.parent.sync();
        reached(step);
        Ok(())
    }

    /// Deletes a folder, if it is there, and what a stop left of the last one. It is renamed first: a stop leaves it
    /// whole under its own name, or gone from there. What can't be deleted stays under `.discarded`, with this one put
    /// in it: it must never keep a start from going on, and the next tries again
    fn discard(&self, end: &str, step: &str) -> Result<(), StoreError> {
        self.clear();
        if !self.has(end)? {
            return Ok(());
        }
        if self.has(DISCARDED)? {
            let inside = format!("{}/{}", self.named(DISCARDED), unguessable()?);
            let (folder, name) = inside.split_once('/').unwrap_or_default();
            let into = self.parent.folder(folder)?;
            self.parent.rename_into(&self.named(end), &into, name)?;
            into.sync();
            self.parent.sync();
            reached(step);
        } else {
            self.rename(end, DISCARDED, step)?;
        }
        self.clear();
        Ok(())
    }

    /// Whether nothing is left of what was discarded
    fn clear(&self) -> bool {
        let name = self.named(DISCARDED);
        let removed = match self.parent.found(&name) {
            Ok(found) if found.is_folder() => self.parent.remove_folder(&name),
            _ => self.parent.remove(&name),
        };
        reached("cleared");
        removed.is_ok()
    }

    /// The ids of the keys that a whole restore opens with, which has not opened yet, the current one's first; none
    /// where there is no such folder, it isn't whole, or its mark isn't one
    fn keys_of(&self, end: &str) -> Result<Vec<String>, StoreError> {
        let mark = format!("{}/{READY}", self.named(end));
        let file = match self.parent.file(&mark) {
            Ok(file) => file,
            Err(error)
                if matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) =>
            {
                return Ok(Vec::new());
            }
            Err(error) => return Err(error.into()),
        };
        let mut said = Vec::new();
        file.take(MOST_READY + 1).read_to_end(&mut said)?;
        if said.len() as u64 > MOST_READY {
            return Ok(Vec::new());
        }
        let Ok(said) = std::str::from_utf8(&said) else {
            return Ok(Vec::new());
        };
        let Some(Value::Object(said)) = parsed(said) else {
            return Ok(Vec::new());
        };
        let Some(Value::Array(ids)) = said.get("keys") else {
            return Ok(Vec::new());
        };
        let ids = ids.iter().map(|id| match id {
            Value::Str(id) => Some(id.clone()),
            _ => None,
        });
        Ok(ids.collect::<Option<_>>().unwrap_or_default())
    }

    /// Whether the data folder is a restore that hasn't opened yet
    fn unopened(&self) -> Result<bool, StoreError> {
        match self.parent.found(&format!("{}/{READY}", self.name)) {
            Ok(_) => Ok(true),
            Err(error)
                if matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) =>
            {
                Ok(false)
            }
            Err(error) => Err(error.into()),
        }
    }

    /// Whether anything in the data folder may be someone's records, which are never deleted here: a profile in the
    /// database, or one that can't be read; anything in `profiles/`; a copy of the database from before an update; and
    /// beside a database that is empty or missing, a log or a journal that holds something
    fn may_hold(&self) -> Result<bool, StoreError> {
        if !self.has("")? {
            return Ok(false);
        }
        let size = |name: &str| match self.parent.found(&format!("{}/{name}", self.name)) {
            Ok(found) => Ok(found.len()),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(0),
            Err(error) => Err(StoreError::from(error)),
        };
        for beside in [
            "before-update.db",
            "before-update-2.db",
            "sanguity.db-journal",
        ] {
            if size(beside)? > 0 {
                return Ok(true);
            }
        }
        match self.parent.folder(&format!("{}/profiles", self.name)) {
            Ok(profiles) if !profiles.entries()?.is_empty() => return Ok(true),
            Ok(_) => {}
            Err(error) if error.kind() == ErrorKind::NotFound => {}
            // something else by that name isn't the app's
            Err(_) => return Ok(true),
        }
        if size(DATABASE)? == 0 {
            return Ok(size("sanguity.db-wal")? > 0);
        }
        Ok(self
            .asked(|db| {
                let made: bool =
                    db.query_row("SELECT EXISTS(SELECT 1 FROM sqlite_master)", [], |row| {
                        row.get(0)
                    })?;
                if !made {
                    return Ok(false);
                }
                Ok(db.query_row(
                    "SELECT EXISTS(SELECT 1 FROM profiles NOT INDEXED)",
                    [],
                    |row| row.get(0),
                )?)
            })
            // one that can't be read may
            .unwrap_or(true))
    }

    /// `ask` of the data folder's database, with nothing in the folder changed
    fn asked<T>(
        &self,
        ask: impl FnOnce(&Connection) -> Result<T, StoreError>,
    ) -> Result<T, StoreError> {
        let path = self.data.data().join(DATABASE);
        let log = self.parent.found(&format!("{}/{DATABASE}-wal", self.name));
        ask(&quiet(&path, log.is_ok_and(|log| log.len() > 0))?)
    }

    /// Whether the data folder has a database that the keys don't open, with nothing of anyone's: a key made anew over
    /// a phone that never had a profile
    fn nobodys(&self, keys: &Keyring) -> Result<bool, StoreError> {
        if !self.has("")? || self.may_hold()? {
            return Ok(false);
        }
        match self.parent.found(&format!("{}/{DATABASE}", self.name)) {
            Ok(found) if found.len() > 0 => {}
            _ => return Ok(false),
        }
        let data = self.data.data();
        self.asked(|db| match gate::key(db, data, Some(keys)) {
            Ok(()) => Ok(false),
            Err(Refusal::OtherKey) => Ok(true),
            // a start that was stopped before the first table
            Err(Refusal::Damaged) => Ok(false),
            Err(refusal) => Err(refusal.into()),
        })
    }

    /// `.replaced` is the data folder again. A stop between the two leaves no data folder, and the next goes on
    fn own_back(&self) -> Result<(), StoreError> {
        self.discard("", "restore_discarded")?;
        self.rename(REPLACED, "", "put_back")
    }

    /// `.restoring` is the data folder. The person's own stays, in `.replaced`
    fn put_in_place(&self) -> Result<(), StoreError> {
        if self.has("")? {
            if !self.has(REPLACED)? {
                self.rename("", REPLACED, "set_aside")?;
            } else if self.unopened()? || !self.may_hold()? {
                // an earlier restore's, or the empty one that an app makes as it opens
                self.discard("", "earlier_discarded")?;
            } else {
                // both may be someone's, and neither is deleted
                return Err(StoreError::Io(ErrorKind::AlreadyExists));
            }
        }
        self.rename(RESTORING, "", "in_place")
    }
}

/// The ids of the keys as `ready.json` has them
fn ids(keys: &Keyring) -> Vec<String> {
    let hex = |id: [u8; 4]| id.iter().map(|byte| format!("{byte:02x}")).collect();
    keys.keys().map(|key| hex(key.id().0)).collect()
}

/// Before each start, with no store open: a restore that waits for the first of these keys is put in place, if the
/// others it needs are there too, and otherwise deleted; the person's own data from before a restore that these keys
/// don't open is the data folder again; and a database without records that they don't open is deleted, as it is nobody's
/// (`phone_backup.before_start`). The data folder is there afterwards, its owner's alone.
///
/// A stop at any moment leaves the data folder as it was, the restored one, or for a moment none, with the person's own
/// whole beside it: run again, it goes on from there. Never are two folders mixed
pub fn swap(folder: &Folder, keys: &Keyring) -> Result<Swapped, StoreError> {
    let site = Site::of(folder)?;
    site.alone(|| {
        let ids = ids(keys);
        let all_held = |need: &[String]| !need.is_empty() && need.iter().all(|id| ids.contains(id));
        site.clear();
        let need = site.keys_of(RESTORING)?;
        let mut done = Swapped::AsItWas;
        if all_held(&need) && need.first() == ids.first() {
            site.put_in_place()?;
            done = Swapped::Restored;
        } else {
            site.discard(RESTORING, "restoring_discarded")?;
            if site.nobodys(keys)? {
                site.discard("", "nobodys_discarded")?;
            }
            if site.has(REPLACED)? {
                let back = if site.unopened()? {
                    !all_held(&site.keys_of("")?)
                } else {
                    !site.may_hold()?
                };
                if back {
                    site.own_back()?;
                    done = Swapped::PutBack;
                }
            }
        }
        if site.has("")? {
            site.parent.folder(&site.name)?.make_private()?;
        } else {
            site.parent.new_folder(&site.name)?;
            site.parent.sync();
        }
        Ok(done)
    })
}

/// The person's own data, set aside for a restore, is the data folder again in place of the restored data, which hasn't
/// opened yet or holds nothing. Says whether it is: not where nothing is set aside, or where what is there may be
/// someone's too
pub fn put_back(folder: &Folder) -> Result<bool, StoreError> {
    let site = Site::of(folder)?;
    site.alone(|| {
        if !site.has(REPLACED)? || !site.unopened()? && site.may_hold()? {
            return Ok(false);
        }
        site.own_back()?;
        Ok(true)
    })
}

/// Whether the phone has records, or may (`phone.holds_records`): in the data folder, or set aside for a restore that
/// hasn't opened yet. Asked without a key, and nothing is written. Yes wherever it can't be told, and so while a store
/// is open on the folder.
///
/// A new key is made only where this says no, and [`restored_waiting`] too: it would never open what is there
pub fn holds_records(folder: &Folder) -> bool {
    let asked = || -> Result<bool, StoreError> {
        let site = Site::of(folder)?;
        site.alone(|| Ok(site.has(REPLACED)? || site.may_hold()?))
    };
    asked().unwrap_or(true)
}

/// Takes out of a restored database who was signed in, and who the install is to an off-site place: that is the install
/// the backup is of (`backup._merge`). All of it is then in the one file
fn forget(db: &Connection) -> Result<(), StoreError> {
    db.pragma_update(None, "query_only", false)?;
    // rolled back as the connection is closed, where one fails
    for sql in [
        "BEGIN IMMEDIATE",
        "DROP TABLE IF EXISTS main.sqlite_stat1",
        "DROP TABLE IF EXISTS main.sqlite_stat4",
        "DELETE FROM sessions NOT INDEXED",
        "DELETE FROM meta NOT INDEXED WHERE k IN ('offsite.uid', 'offsite.recovery')",
        "COMMIT",
    ] {
        db.execute(sql, [])?;
    }
    let busy: i64 = db.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |row| row.get(0))?;
    if busy != 0 {
        return Err(StoreError::Busy);
    }
    Ok(())
}

/// Whether a restore is whole and hasn't opened yet: it waits for [`swap`], or is in place and no start on it has come as
/// far as [`opened`]. For as long as it is so, no new key may be made
pub fn restored_waiting(folder: &Folder) -> Result<bool, StoreError> {
    let site = Site::of(folder)?;
    Ok(!site.keys_of(RESTORING)?.is_empty() || site.unopened()?)
}

/// A new empty folder beside the data folder for a restore to be unpacked into, in place of what a stopped one left. An
/// earlier restore that is whole and waits goes too: the caller asks [`restored_waiting`] first
pub fn restoring(folder: &Folder) -> Result<Folder, StoreError> {
    let site = Site::of(folder)?;
    site.alone(|| {
        site.discard(RESTORING, "restoring_discarded")?;
        site.parent.new_folder(&site.named(RESTORING))?;
        site.parent.sync();
        Ok(Folder::new(site.path(RESTORING)))
    })
}

/// What was unpacked into [`restoring`]'s folder is the one that the next [`swap`] puts in place: its database is a
/// phone's own ([`sound`](crate::phone::sound)), a start on it with these keys would pass, and all of it is on the disk.
/// Who was signed in where the backup was made, and that install's off-site identity, are taken out of it.
/// No store may be open on it. `time` is what its database may be asked for, as a backup's
/// ([`Limits::time`](crate::backup::read::Limits::time)).
///
/// Refused as [`Unsound::Indexes`], where nothing else is wrong, it can be opened and its indexes made again
/// ([`mend_indexes`](crate::phone::mend_indexes)), and asked once more
pub fn make_ready(folder: &Folder, keys: &Keyring, time: Duration) -> Result<(), Unsound> {
    let site = Site::of(folder)?;
    let path = site.path(RESTORING);
    let named = site.named(RESTORING);
    // before anything else is asked of the database: nothing in it is trusted yet
    let held = site.alone(|| {
        // held to the end: another restore may take the name while this one is looked at
        let held = site.parent.folder(&named).map_err(StoreError::from)?;
        // one that is there says nothing of this look
        held.remove(READY)?;
        held.sync();
        for beside in ["-journal", "-wal"] {
            let found = held.found(&format!("{DATABASE}{beside}"));
            if found.is_ok_and(|found| found.len() > 0) {
                return Err(Unsound::Refused(Refusal::HotJournal));
            }
        }
        let database = held.file(DATABASE).map_err(StoreError::from)?;
        if !can_be_written(database)? {
            return Err(Unsound::Damaged);
        }
        let db = open::of_a_backup(&path.join(DATABASE), time)?;
        known(&db)?;
        open::raise_length(&db)?;
        let phone = false;
        holds(&Read {
            db: &db,
            keys,
            phone,
        })?;
        forget(&db)?;
        Ok::<_, Unsound>(held)
    })?;
    gate::look_phone(&path, keys).map_err(Unsound::Refused)?;
    reached("looked");
    site.alone(|| {
        let there = site.parent.found(&named).map_err(StoreError::from)?;
        if !there.same(&held.itself().map_err(StoreError::from)?) {
            return Err(StoreError::from(Refusal::RestoreUnderWay).into());
        }
        held.make_private().map_err(StoreError::from)?;
        held.sync_each()?;
        reached("on_disk");
        let ids = ids(keys).into_iter().map(Value::Str).collect();
        let mark = Object::from([("keys", Value::Array(ids))]);
        // the drive itself is asked for this one, and so for all before it
        held.write_private(READY, json::write(&Value::Object(mark), SPACED).as_bytes())?;
        reached("ready");
        Ok(())
    })
}

/// The last step of a start (`phone_backup.opened`): the restored data has opened, so what it replaced is deleted, and
/// then the mark that it hasn't. Where nothing was restored, nothing is done.
///
/// An error stops the start, with both as they were or the mark still there: a record added from then on must never be
/// taken for part of a restore that hasn't opened. `Damaged` where the restored database isn't sound: what it replaced
/// may be the better
pub fn opened(store: &Store, mended: &Mended) -> Result<(), StoreError> {
    if !store.phone {
        return Ok(());
    }
    let site = Site::of(&store.folder)?;
    let _alone = site.parent.alone(WAIT)?;
    if !site.unopened()? {
        return Ok(());
    }
    if site.has(REPLACED)? {
        if !mended.sound {
            return Err(StoreError::Damaged);
        }
        site.discard(REPLACED, "replaced_discarded")?;
    }
    let data = site.parent.folder(&site.name)?;
    data.remove(READY)?;
    data.sync();
    reached("mark_gone");
    Ok(())
}

#[cfg(test)]
#[path = "../../tests/unit/phone_swap.rs"]
mod tests;
