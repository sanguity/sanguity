//! The runs of backups and off-site copies, and the contacts made with other computers
//!
//! - `backup_runs` and `offsite_runs` are one shape: a function takes the table by the kind of its runs,
//!   `runs::busy::<BackupKind>(..)` or `runs::busy::<OffsiteKind>(..)`. Each keeps its last [`KEPT`] runs, so what
//!   reads one whole reads no more than these.
//! - A run is asked for ([`ask`]) where none waits or runs, and is [`claim`]ed by one. Who has it says its steps and how
//!   it ended. What a stopped server left is marked as the next one starts: [`mark_left_backups`] and
//!   [`mark_left_offsite`].
//! - [`contacts`]: each host contacted, for what and how often. Its lines in the history are the history's
//!   (`crate::activity`).
//!
//! What a run says is a sentence, and its `result` JSON: who runs it writes and reads both.

use std::marker::PhantomData;

pub use super::install::job_queue::Unsound;
use super::UserId;
use crate::activity::named;
use crate::error::StoreError;
use crate::tx::{Read, Write};

/// How many runs each table keeps: asking for one removes those before
pub const KEPT: i64 = 100;

/// What a backup or a check that a stop ended says (`backup_jobs.INTERRUPTED`)
pub const BACKUP_INTERRUPTED: &str =
    "Interrupted: the app stopped while this ran. Nothing was changed; start it again.";

/// What an off-site run that a stop ended says (`offsite_jobs.Refused.INTERRUPTED`)
pub const OFFSITE_INTERRUPTED: &str = "Interrupted: the app stopped while this ran. Start it again, or wait for the next scheduled try.";

named! {
    /// What a run of `backup_runs` does
    BackupKind {
        Backup = "backup",
        Check = "check",
    }
}

named! {
    /// What a run of `offsite_runs` does
    OffsiteKind {
        Upload = "upload",
        Check = "check",
        Fetch = "fetch",
        Prune = "prune",
        Rekey = "rekey",
        List = "list",
    }
}

named! {
    /// Who asked for a run. `Update`, the backup before an update, is of `backup_runs` alone
    Origin {
        Manual = "manual",
        Schedule = "schedule",
        Update = "update",
    }
}

named! {
    State {
        Queued = "queued",
        Running = "running",
        Done = "done",
        Failed = "failed",
    }
}

mod table {
    /// What a kind says of its table
    pub trait Table: Copy {
        const NAME: &'static str;
        /// How its size is read: an off-site run has none
        const SIZE: &'static str;
        /// What a run that failed leaves of its stage
        const FAILED_STAGE: &'static str;
        fn text(self) -> &'static str;
        fn of(text: &str) -> Option<Self>;
    }
}
use table::Table;

/// A kind of run, which names the table its runs are in
pub trait Kind: Table {}

macro_rules! kind {
    ($name:ident, $table:literal, $size:literal, $stage:literal) => {
        impl Table for $name {
            const NAME: &'static str = $table;
            const SIZE: &'static str = $size;
            const FAILED_STAGE: &'static str = $stage;

            fn text(self) -> &'static str {
                self.as_str()
            }

            fn of(text: &str) -> Option<Self> {
                Self::named(text)
            }
        }

        impl Kind for $name {}
    };
}

kind!(BackupKind, "backup_runs", "size", "stage");
kind!(OffsiteKind, "offsite_runs", "NULL", "NULL");

/// A run's number in the table of its kind, so that one table's is never taken for the other's
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RunId<K> {
    pub number: i64,
    kind: PhantomData<K>,
}

impl<K: Kind> RunId<K> {
    pub const fn new(number: i64) -> Self {
        Self {
            number,
            kind: PhantomData,
        }
    }
}

/// A run as it is kept
#[derive(Clone, PartialEq, Eq)]
pub struct Run<K> {
    pub id: RunId<K>,
    pub kind: K,
    pub origin: Origin,
    pub state: State,
    /// The backup it makes, checks, sends or brings back, by name
    pub file: Option<String>,
    /// A backup's, in bytes
    pub size: Option<i64>,
    pub stage: Option<String>,
    pub done: Option<i64>,
    pub total: Option<i64>,
    /// What a check found
    pub ok: Option<bool>,
    pub message: Option<String>,
    /// JSON
    pub result: Option<String>,
    /// The admin who asked; none for the schedule and the command line, or where the account was removed
    pub by: Option<UserId>,
    pub by_name: String,
    pub created: i64,
    pub started: Option<i64>,
    pub finished: Option<i64>,
}

impl<K> std::fmt::Debug for Run<K> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Run")
    }
}

/// What a run is asked for with
#[derive(Clone, Copy)]
pub struct Ask<'a, K> {
    pub kind: K,
    pub origin: Origin,
    pub file: Option<&'a str>,
    pub by: Option<UserId>,
    /// The admin's name now, or who asks where no account does
    pub by_name: &'a str,
}

/// How a run ended that did what it was asked
#[derive(Clone, Copy, Default)]
pub struct End<'a> {
    /// A backup's size in bytes, which no other run has
    pub size: Option<i64>,
    pub ok: Option<bool>,
    pub message: Option<&'a str>,
    /// JSON
    pub result: Option<&'a str>,
}

/// What a run in hand or ended well notes in its result, by the key it has there
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Note {
    /// The key envelopes it was about to send
    Sent,
    /// The key envelopes that hold no lease, however it ends
    Retired,
}

/// What came of the runs a stop left
#[derive(Debug, Default)]
pub struct Left {
    /// Backups that were whole
    pub finished: usize,
    pub failed: usize,
    /// Those among the failed whose kind or file can't be read
    pub unread: Vec<Unsound>,
}

/// Runs as they are listed: one that can't be read is said in its place
pub type Runs<K> = Vec<Result<Run<K>, Unsound>>;

/// The run of that number
pub fn get<K: Kind>(of: &Read<'_>, id: RunId<K>) -> Result<Option<Run<K>>, StoreError> {
let _ = (of, id);
Ok(None)
}

/// The first run that waits or is under way
pub fn busy<K: Kind>(of: &Read<'_>) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
let _ = of;
Ok(None)
}

/// Whether a run waits or is under way, whatever else its row holds
pub fn is_busy<K: Kind>(of: &Read<'_>) -> Result<bool, StoreError> {
let _ = of;
Ok(false)
}

/// The numbers of the runs that wait, oldest first
pub fn queued<K: Kind>(of: &Read<'_>) -> Result<Vec<RunId<K>>, StoreError> {
let _ = of;
Ok(Vec::new())
}

/// The newest `most` runs, newest first
pub fn newest<K: Kind>(of: &Read<'_>, most: u32) -> Result<Runs<K>, StoreError> {
let _ = (of, most);
Ok(Vec::new())
}

/// The runs of `kinds` that are done or failed, newest first, but for those whose message is one of `unsaid`: how the
/// spells of failures, the next try and the warnings are told
pub fn ended<K: Kind>(of: &Read<'_>, kinds: &[K], unsaid: &[&str]) -> Result<Runs<K>, StoreError> {
let _ = (of, kinds, unsaid);
Ok(Vec::new())
}

/// The last run of the kind that is done or failed, before the run `before` where one is given
pub fn last_ended<K: Kind>(
    of: &Read<'_>,
    kind: K,
    before: Option<RunId<K>>,
) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
let _ = (of, kind, before);
Ok(None)
}

/// The last run of the kind that is done, of that backup where one is given
pub fn last_done<K: Kind>(
    of: &Read<'_>,
    kind: K,
    file: Option<&str>,
) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
let _ = (of, kind, file);
Ok(None)
}

/// The checks of backups that are done, oldest first: a backup's last is how it stands
pub fn checks(of: &Read<'_>) -> Result<Runs<BackupKind>, StoreError> {
let _ = of;
Ok(Vec::new())
}

/// Whether a run of the kind was asked for after `since`. Only a whole number says when one was
pub fn asked_since<K: Kind>(of: &Read<'_>, kind: K, since: i64) -> Result<bool, StoreError> {
let _ = (of, kind, since);
Ok(false)
}

/// The off-site runs that are done and have a result, newest first
pub fn results(of: &Read<'_>) -> Result<Runs<OffsiteKind>, StoreError> {
let _ = of;
Ok(Vec::new())
}

/// The off-site runs, ended or not, whose result has that key somewhere in it, oldest first
pub fn noting(of: &Read<'_>, note: Note) -> Result<Runs<OffsiteKind>, StoreError> {
let _ = (of, note);
Ok(Vec::new())
}

/// Asks for a run and returns its number; none, and nothing asked, where one waits or is under way
pub fn ask<K: Kind>(
    into: &Write<'_>,
    ask: &Ask<'_, K>,
    now: i64,
) -> Result<Option<RunId<K>>, StoreError> {
let _ = (into, ask, now);
Ok(None)
}

/// Takes a run that waits: it is under way, and the caller's alone. None where another has it, or it waits no longer.
/// One that can't be read is failed here, with `unreadable` for its message, and given as an [`Unsound`] to be said in
/// the log.
///
/// Save it in a write of its own before the work starts
pub fn claim<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    now: i64,
    unreadable: &str,
) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
let _ = (into, id, now, unreadable);
Ok(None)
}

/// Names the backup that the run makes or sends; with a stage, the run is at that one. Save it before the database is
/// copied
pub fn name_file<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    file: &str,
    stage: Option<&str>,
) -> Result<bool, StoreError> {
let _ = (into, id, file, stage);
Ok(false)
}

/// The run is at this stage, and how much of it is done, of how much
pub fn step<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    stage: &str,
    at: Option<(i64, i64)>,
) -> Result<bool, StoreError> {
let _ = (into, id, stage, at);
Ok(false)
}

/// Notes a result of an off-site run that is still under way, or takes it away: it stays where the run fails. Save it
/// before an envelope it notes is sent
pub fn note(
    into: &Write<'_>,
    id: RunId<OffsiteKind>,
    result: Option<&str>,
) -> Result<bool, StoreError> {
let _ = (into, id, result);
Ok(false)
}

/// The run did what it was asked
pub fn finish<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    end: &End<'_>,
    now: i64,
) -> Result<bool, StoreError> {
let _ = (into, id, end, now);
Ok(false)
}

/// The run under way failed, for the reason given; says whether it was under way
pub fn fail<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    message: &str,
    now: i64,
) -> Result<bool, StoreError> {
let _ = (into, id, message, now);
Ok(false)
}

/// Puts an off-site run that an update stopped back among those that wait, as it was asked for; its result stays. Says
/// whether it was under way
pub fn requeue(into: &Write<'_>, id: RunId<OffsiteKind>) -> Result<bool, StoreError> {
let _ = (into, id);
Ok(false)
}

/// Ends the runs that wait, of that origin or of any: the update they were for is over, or off-site copies are turned
/// off. Says how many
pub fn fail_queued<K: Kind>(
    into: &Write<'_>,
    origin: Option<Origin>,
    message: &str,
    now: i64,
) -> Result<usize, StoreError> {
let _ = (into, origin, message, now);
Ok(0)
}

/// Marks what a stop left of the backups and checks, as the server starts (`backup_jobs.recover`): a backup whose file
/// is there is done, as it has its name only once it is whole, and anything else failed. `size` is asked for the size of
/// the backup of a name, none where it isn't one that is there
pub fn mark_left_backups(
    into: &Write<'_>,
    now: i64,
    size: impl FnMut(&str) -> Option<i64>,
) -> Result<Left, StoreError> {
let _ = (into, now, size);
Ok(Left::default())
}

/// Marks the off-site runs a stop left as failed, as the server starts (`offsite_jobs.recover`), and says how many
pub fn mark_left_offsite(into: &Write<'_>, now: i64) -> Result<usize, StoreError> {
let _ = (into, now);
Ok(0)
}

/// The hosts contacted, each by what for and for whom, with when and how often (`outside.py`)
pub mod contacts {
    use super::Unsound;
    use crate::error::StoreError;
    use crate::rows::sharing::unsaid;
    use crate::rows::ProfileId;
    use crate::sealed::Sealed;
    use crate::tx::{Read, Write};

    /// A host contacted for a profile, or for the install
    pub struct Contact {
        pub id: i64,
        pub profile: Option<ProfileId>,
        pub purpose: String,
        pub host: Sealed<String>,
        pub first: i64,
        pub last: i64,
        pub count: i64,
    }

    unsaid!(Contact);

    /// A contact noted
    #[derive(Debug, Clone, PartialEq, Eq)]
    pub struct Noted {
        pub id: i64,
        /// Those for the same whose host can't be read: one of them may be this one, which is then there twice
        pub unread: Vec<Unsound>,
    }

    /// Notes that `host` is about to be contacted: counted where it was before for the same, else new. Its line in the
    /// history is the caller's to write in the same write (`outside.record`)
    pub fn note(
        into: &Write<'_>,
        profile: Option<ProfileId>,
        purpose: &str,
        host: &str,
        now: i64,
    ) -> Result<Noted, StoreError> {
let _ = (into, profile, purpose, host, now);
Ok(Noted {
 id: 0,
 unread: Vec::new(),
 })
}

    /// Every contact, the install's own and each profile's, the last contacted first: for an admin
    pub fn all(of: &Read<'_>) -> Result<Vec<Result<Contact, Unsound>>, StoreError> {
let _ = of;
Ok(Vec::new())
}

    /// The contacts for these profiles and no other, the last contacted first
    pub fn of_profiles(
        of: &Read<'_>,
        profiles: &[ProfileId],
    ) -> Result<Vec<Result<Contact, Unsound>>, StoreError> {
let _ = (of, profiles);
Ok(Vec::new())
}

    /// How many there are
    pub fn count(of: &Read<'_>) -> Result<i64, StoreError> {
let _ = of;
Ok(0)
}

}
