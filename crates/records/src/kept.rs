//! What is kept in memory of a profile's records until they change

use std::any::Any;
use std::collections::HashMap;
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::thread::{self, ThreadId};
use std::time::Duration;

use crate::assemble::Assembled;
use crate::error::LogicError;
use crate::meds::doses::Dose;

pub use crate::snapshot::key::Key;

/// Whether what is made is kept: not where it is read inside a change that may be taken back
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Keep {
    Yes,
    No,
}

/// What reads the records and has its answer kept with them
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Reader {
    pub name: &'static str,
    /// Whether its answer says anything of the doses, so that a logged one takes it away. What makes the answer is given
    /// all of [`Assembled`]: one that says false reads neither the doses, nor [`Assembled::page`] or
    /// [`Assembled::whole`], which hold them, or its answer is kept past a logged dose.
    pub doses: bool,
}

/// Everything besides the records that an answer was made with
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Stamp(pub Box<[u8]>);

/// A reader's answer for one person
pub(crate) type Made = (Reader, Option<i64>);
pub(crate) type Answer = (Stamp, Arc<dyn Any + Send + Sync>);

/// How long one waits for another that is making what it asks for
const WAIT: Duration = Duration::from_secs(30);

/// None: a profile with no records
type Held = Option<Arc<Assembled>>;

/// The records of the profiles last asked for
pub struct KeptRecords {
    profiles: usize,
    wait: Duration,
    state: Mutex<State>,
    made: Condvar,
}

#[derive(Default)]
struct State {
    /// The one asked for longest ago first, one of a profile at most
    kept: Vec<(Key, Held)>,
    /// What is being made, and by which thread
    making: Vec<(Key, ThreadId)>,
    /// How often a profile's were dropped
    forgets: u64,
}

impl State {
    /// What is kept at `key`, now the last asked for
    fn hit(&mut self, key: &Key) -> Option<Held> {
        let at = self.kept.iter().position(|(k, _)| k == key)?;
        let entry = self.kept.remove(at);
        let held = entry.1.clone();
        self.kept.push(entry);
        Some(held)
    }

    fn maker(&self, key: &Key) -> Option<ThreadId> {
        let making = self.making.iter().find(|(k, _)| k == key);
        making.map(|(_, thread)| *thread)
    }
}

/// Says that a key is no longer being made, however the making ended
struct Making<'a> {
    records: &'a KeptRecords,
    key: &'a Key,
}

impl Drop for Making<'_> {
    fn drop(&mut self) {
        let mut state = self.records.state();
        state.making.retain(|(key, _)| key != self.key);
        drop(state);
        self.records.made.notify_all();
    }
}

impl KeptRecords {
    /// Keeps the records of at most `profiles` profiles
    pub fn new(profiles: usize) -> KeptRecords {
        KeptRecords {
            profiles,
            wait: WAIT,
            state: Mutex::default(),
            made: Condvar::new(),
        }
    }

    /// The same, waiting at most `wait` for another that is making what is asked for
    pub fn waiting(mut self, wait: Duration) -> KeptRecords {
        self.wait = wait;
        self
    }

    fn state(&self) -> MutexGuard<'_, State> {
        // nothing is made while it is held, so it is whole even after a panic
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The records at `key`: those kept, else what `make` makes, which is kept unless `keep` says no. While one makes
    /// them, others asking for the same wait. A failed make keeps nothing, and one of an older revision doesn't take the
    /// place of a newer one's. `key` and the rows `make` reads are read from one state of the database.
    pub fn get<E: From<LogicError>>(
        &self,
        key: &Key,
        keep: Keep,
        make: impl FnOnce() -> Result<Option<Assembled>, E>,
    ) -> Result<Option<Arc<Assembled>>, E> {
        let me = thread::current().id();
        let mut state = self.state();
        if let Some(held) = state.hit(key) {
            return Ok(held);
        }
        let mut making = None;
        let mut forgets = 0;
        if keep == Keep::Yes {
            // a make that asks for its own key would wait for itself
            if state.maker(key).is_some_and(|thread| thread != me) {
                let waited = self
                    .made
                    .wait_timeout_while(state, self.wait, |state| state.maker(key).is_some());
                state = waited.unwrap_or_else(PoisonError::into_inner).0;
                if let Some(held) = state.hit(key) {
                    return Ok(held);
                }
            }
            if state.maker(key).is_none() {
                state.making.push((key.clone(), me));
                making = Some(Making { records: self, key });
            }
            forgets = state.forgets;
        }
        drop(state);
        let held = make()?.map(Arc::new);
        if keep == Keep::Yes {
            let mut state = self.state();
            // what was read before a profile was dropped may be what was dropped
            let newer = state.kept.iter().any(|(k, _)| {
                (k.profile, k.created) == (key.profile, key.created) && k.rev > key.rev
            });
            if state.forgets == forgets && !newer {
                state.kept.retain(|(k, _)| k.profile != key.profile);
                state.kept.push((key.clone(), held.clone()));
                let over = state.kept.len().saturating_sub(self.profiles);
                state.kept.drain(..over);
            }
        }
        drop(making);
        Ok(held)
    }

    /// Whether records are kept at `key`; which were asked for last stays as it was
    pub fn holds(&self, key: &Key) -> bool {
        let state = self.state();
        state
            .kept
            .iter()
            .any(|(k, held)| k == key && held.is_some())
    }

    /// After a dose was logged, which alone moved the records from `was` to `now`: the kept records with these doses,
    /// all else shared
    pub fn doses(&self, was: &Key, now: Key, doses: Vec<Dose>) {
        if (was.profile, &was.created) != (now.profile, &now.created) {
            return;
        }
        let mut state = self.state();
        let Some(at) = state.kept.iter().position(|(k, _)| k == was) else {
            return;
        };
        let (_, held) = state.kept.remove(at);
        let held = held.map(|old| {
            let new = Assembled::new(
                Arc::clone(&old.records),
                doses.into(),
                Arc::clone(&old.parts),
            );
            let answers = old.answers().clone();
            new.answers()
                .extend(answers.into_iter().filter(|(made, _)| !made.0.doses));
            Arc::new(new)
        });
        // in its place: a logged dose asks for nothing
        state.kept.insert(at, (now, held));
    }

    /// Drops what is kept of every profile, as after a restore, when a key may come again for other records
    pub fn forget_all(&self) {
        let mut state = self.state();
        state.kept.clear();
        state.forgets = state.forgets.wrapping_add(1);
    }

    /// Drops what is kept of a profile
    pub fn forget(&self, profile: i64) {
        let mut state = self.state();
        state.kept.retain(|(key, _)| key.profile != profile);
        state.forgets = state.forgets.wrapping_add(1);
    }
}

impl Assembled {
    fn answers(&self) -> MutexGuard<'_, HashMap<Made, Answer>> {
        self.made.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// What a reader makes of these records for `who`, kept with them and made again when `stamp` differs
    pub fn made<T: Send + Sync + 'static>(
        &self,
        what: Reader,
        who: Option<i64>,
        stamp: Stamp,
        make: impl FnOnce(&Assembled) -> Result<T, LogicError>,
    ) -> Result<Arc<T>, LogicError> {
        let kept = self.answers().get(&(what, who)).cloned();
        if let Some((with, answer)) = kept
            && with == stamp
            && let Ok(answer) = answer.downcast::<T>()
        {
            return Ok(answer);
        }
        let answer = Arc::new(make(self)?);
        self.answers().insert((what, who), (stamp, answer.clone()));
        Ok(answer)
    }
}
