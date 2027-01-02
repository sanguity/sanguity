//! The marks of the receiver's database about cycle records, and their deletion, as `Store.cycle_purge` and
//! `_cycle_sweep_slot` of `watch/receiver.py` make them. A deletion is three steps, in this order:
//!
//! 1. [`WatchDb::expect_rewritten`], with the digest each archived upload will have once it is rewritten, so that a
//!    catch-up after a stop takes none of them for a new one;
//! 2. the caller rewrites those uploads;
//! 3. [`WatchDb::delete_cycle`].
//!
//! A stop between any two, or a step that fails, leaves the deletion to be done again.

use std::io::ErrorKind;

use rusqlite::params;

use crate::error::StoreError;
use crate::files::{Entry, Held};
use crate::watchdb::{Moment, NAME, WatchDb, set_meta};

/// The token of the deletion that was done last
pub(super) const PURGED: &str = "cycle_purged";
/// When it was done
pub(super) const PURGED_AT: &str = "cycle_purged_at";

/// The marks a deletion sets
const MARKS_OF_IT: [&str; 4] = ["cycle_clean", "cycle_left_out", PURGED, PURGED_AT];

/// Those marks as they are, in that order; none for one that isn't there
type Standing = [Option<String>; 4];

/// A deletion that was asked for and done
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Deleted {
    /// As the app asked for it
    pub token: String,
    pub at: Option<String>,
}

/// What the database says of its cycle records
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Marks {
    /// Whether they were deleted, and the archive cleaned, since anything last came that holds one
    pub clean: bool,
    /// Which rules it was cleaned by (`cycle.LEFT_OUT`)
    pub left_out: Option<String>,
    /// The deletion asked for that was done, until it is forgotten
    pub deleted: Option<Deleted>,
}

impl WatchDb {
    pub fn marks(&self) -> Result<Marks, StoreError> {
        let deleted = match self.meta(PURGED)? {
            Some(token) => Some(Deleted {
                token,
                at: self.meta(PURGED_AT)?,
            }),
            None => None,
        };
        Ok(Marks {
            clean: self.meta("cycle_clean")?.as_deref() == Some("1"),
            left_out: self.meta("cycle_left_out")?,
            deleted,
        })
    }

    /// Forgets which deletion was done, once the app no longer asks for it, and saves; `since` as [`WatchDb::save`]'s.
    /// Where the save fails it is not forgotten
    pub fn forget_done(&mut self, since: Moment) -> Result<(), StoreError> {
        let [clean, left_out, ..] = self.standing()?;
        self.mark_and_save([clean, left_out, None, None], Some(since))
    }

    /// The first step of a deletion. Each pair is an archived upload's digest as it is now and the one it will have once
    /// rewritten: the second is noted as an upload the database has only where the first is one, so that an upload not
    /// taken yet is still taken, once. Then it saves; `since` as [`WatchDb::save`]'s. Nothing where there is no pair.
    ///
    /// A database with no room for the digests has its cycle records taken out first, to make some, with no mark of the
    /// deletion; `Full` where that isn't enough
    pub fn expect_rewritten(
        &mut self,
        pairs: &[(String, String)],
        now: Moment,
        since: Moment,
    ) -> Result<(), StoreError> {
        if pairs.is_empty() {
            return Ok(());
        }
        let at = now.utc()?.without_micros().isoformat();
        match self.note(pairs, &at) {
            Err(StoreError::Full) => {
                self.db.execute("DELETE FROM cycle", [])?;
                self.note(pairs, &at)?;
            }
            noted => noted?,
        }
        self.save(since)
    }

    /// The second digest of each pair whose first the database has, all of them or none
    fn note(&mut self, pairs: &[(String, String)], at: &str) -> Result<(), StoreError> {
        let all = self.db.transaction()?;
        for (archived, rewritten) in pairs {
            all.prepare_cached(
                "INSERT OR IGNORE INTO processed SELECT 0, ?2, ?3 \
                 WHERE EXISTS(SELECT 1 FROM processed WHERE digest = ?1)",
            )?
            .execute(params![archived, rewritten, at])?;
        }
        all.commit()?;
        Ok(())
    }

    /// The last step of a deletion: takes out every cycle record, leaves nothing of what was deleted in the database's
    /// free pages, marks the archive as cleaned by the rules `left_out`, and saves where the slot has anything of its
    /// own or a deletion was asked for; `since` as [`WatchDb::save`]'s. Where it fails, the marks are as they were, so
    /// that the deletion is still to be done: on the same database, or after `Busy` on one opened again.
    ///
    /// With `asked`, the deletion the app asked for, the databases set aside as unreadable go too, as nothing can be
    /// taken out of them; where one can't be removed, the deletion isn't marked as done, and this gives false
    pub fn delete_cycle(
        &mut self,
        left_out: &str,
        asked: Option<&str>,
        now: Moment,
        since: Moment,
    ) -> Result<bool, StoreError> {
        let at = now.utc()?.without_micros().isoformat();
        let removed = asked.is_none() || self.remove_set_aside()?;
        let own = self.own()?;
        self.db.execute("DELETE FROM cycle", [])?;
        self.db.execute_batch("VACUUM")?;
        let [_, _, mut token, mut done_at] = self.standing()?;
        if let Some(asked) = asked.filter(|_| removed) {
            (token, done_at) = (Some(asked.to_owned()), Some(at));
        }
        let marks = [
            Some("1".to_owned()),
            Some(left_out.to_owned()),
            token,
            done_at,
        ];
        self.mark_and_save(marks, (own || asked.is_some()).then_some(since))?;
        Ok(removed)
    }

    fn standing(&self) -> Result<Standing, StoreError> {
        let [clean, left_out, token, at] = MARKS_OF_IT.map(|mark| self.meta(mark));
        Ok([clean?, left_out?, token?, at?])
    }

    fn put(&mut self, marks: &Standing) -> Result<(), StoreError> {
        let all = self.db.transaction()?;
        for (mark, value) in MARKS_OF_IT.into_iter().zip(marks) {
            match value {
                Some(value) => set_meta(&all, mark, value)?,
                None => {
                    all.execute("DELETE FROM meta WHERE k = ?1", [mark])?;
                }
            }
        }
        all.commit()?;
        Ok(())
    }

    /// Sets the marks and, with a moment, saves; where either fails they are as they were
    fn mark_and_save(&mut self, marks: Standing, since: Option<Moment>) -> Result<(), StoreError> {
        let earlier = self.standing()?;
        self.put(&marks)?;
        let Some(since) = since else {
            return Ok(());
        };
        if let Err(error) = self.save(since) {
            self.put(&earlier)?;
            return Err(error);
        }
        Ok(())
    }

    /// Removes the databases set aside as unreadable; false where one of them stays
    fn remove_set_aside(&self) -> Result<bool, StoreError> {
        let held = match Held::open(&self.at) {
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(true),
            held => held?,
        };
        let aside = format!("{NAME}.unreadable-");
        let mut all = true;
        for (name, kind) in held.entries()? {
            if name.to_str().is_some_and(|name| name.starts_with(&aside)) {
                all &= kind != Entry::Folder && held.remove(&name).is_ok();
            }
        }
        Ok(all)
    }
}
