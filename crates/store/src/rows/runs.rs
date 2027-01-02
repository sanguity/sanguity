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

use rusqlite::{Params, Row, params, params_from_iter};

pub use super::install::job_queue::Unsound;
use super::sharing::each;
use super::{Cells, UserId};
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

/// A column that holds one of a set of names: `Body` where it holds none of them
fn name_of<N>(
    cells: &mut Cells<'_, '_>,
    table: &'static str,
    column: &'static str,
    of: fn(&str) -> Option<N>,
) -> Result<N, StoreError> {
    let held: String = cells.next(column)?;
    of(&held).ok_or(StoreError::Body { table, column })
}

fn columns<K: Kind>() -> String {
    format!(
        "id, kind, origin, state, file, {}, stage, done, total, ok, message, result, created_by, created_name, created,
             started, finished",
        K::SIZE
    )
}

fn read<K: Kind>(row: &Row<'_>) -> Result<Run<K>, StoreError> {
    let mut cells = Cells::new(K::NAME, row);
    Ok(Run {
        id: RunId::new(cells.next("id")?),
        kind: name_of(&mut cells, K::NAME, "kind", K::of)?,
        origin: name_of(&mut cells, K::NAME, "origin", Origin::named)?,
        state: name_of(&mut cells, K::NAME, "state", State::named)?,
        file: cells.next("file")?,
        size: cells.next("size")?,
        stage: cells.next("stage")?,
        done: cells.next("done")?,
        total: cells.next("total")?,
        ok: cells.next::<Option<i64>>("ok")?.map(|ok| ok != 0),
        message: cells.next("message")?,
        result: cells.next("result")?,
        by: cells.next::<Option<i64>>("created_by")?.map(UserId),
        by_name: cells.next("created_name")?,
        created: cells.next("created")?,
        started: cells.next("started")?,
        finished: cells.next("finished")?,
    })
}

/// Runs as they are listed: one that can't be read is said in its place
pub type Runs<K> = Vec<Result<Run<K>, Unsound>>;

/// The runs that `held` holds, its `?`s being `values`
fn find<K: Kind>(of: &Read<'_>, held: &str, values: impl Params) -> Result<Runs<K>, StoreError> {
    let sql = format!("SELECT {} FROM {} WHERE {held}", columns::<K>(), K::NAME);
    each(of, &sql, values, read)
}

/// Changes one run, and says whether there was one to change
fn one<K: Kind>(into: &Write<'_>, sets: &str, values: impl Params) -> Result<bool, StoreError> {
    let sql = format!("UPDATE {} SET {sets}", K::NAME);
    Ok(into.db()?.execute(&sql, values)? > 0)
}

/// The run of that number
pub fn get<K: Kind>(of: &Read<'_>, id: RunId<K>) -> Result<Option<Run<K>>, StoreError> {
    let found = find(of, "id = ?1", [id.number])?.pop();
    found.transpose().map_err(|unsound| unsound.error)
}

/// The first run that waits or is under way
pub fn busy<K: Kind>(of: &Read<'_>) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
    Ok(find(of, "state IN ('queued', 'running') ORDER BY id LIMIT 1", [])?.pop())
}

/// Whether a run waits or is under way, whatever else its row holds
pub fn is_busy<K: Kind>(of: &Read<'_>) -> Result<bool, StoreError> {
    let sql = format!(
        "SELECT EXISTS(SELECT 1 FROM {} WHERE state IN ('queued', 'running'))",
        K::NAME
    );
    Ok(of.db.query_row(&sql, [], |row| row.get(0))?)
}

/// The numbers of the runs that wait, oldest first
pub fn queued<K: Kind>(of: &Read<'_>) -> Result<Vec<RunId<K>>, StoreError> {
    let sql = format!(
        "SELECT id FROM {} WHERE state = 'queued' ORDER BY id",
        K::NAME
    );
    let mut statement = of.db.prepare(&sql)?;
    let found = statement.query_map([], |row| row.get(0).map(RunId::new))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// The newest `most` runs, newest first
pub fn newest<K: Kind>(of: &Read<'_>, most: u32) -> Result<Runs<K>, StoreError> {
    find(of, "1 ORDER BY id DESC LIMIT ?1", [most])
}

/// The runs of `kinds` that are done or failed, newest first, but for those whose message is one of `unsaid`: how the
/// spells of failures, the next try and the warnings are told
pub fn ended<K: Kind>(of: &Read<'_>, kinds: &[K], unsaid: &[&str]) -> Result<Runs<K>, StoreError> {
    let marks = |many: usize| vec!["?"; many].join(", ");
    let held = format!(
        "state IN ('done', 'failed') AND kind IN ({}) AND IFNULL(message, '') NOT IN ({}) ORDER BY id DESC",
        marks(kinds.len()),
        marks(unsaid.len())
    );
    let kinds = kinds.iter().map(|kind| kind.text());
    find(
        of,
        &held,
        params_from_iter(kinds.chain(unsaid.iter().copied())),
    )
}

/// The last run of the kind that is done or failed, before the run `before` where one is given
pub fn last_ended<K: Kind>(
    of: &Read<'_>,
    kind: K,
    before: Option<RunId<K>>,
) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
    Ok(find(
        of,
        "state IN ('done', 'failed') AND kind = ?1 AND (?2 IS NULL OR id < ?2) ORDER BY id DESC LIMIT 1",
        params![kind.text(), before.map(|run| run.number)],
    )?
    .pop())
}

/// The last run of the kind that is done, of that backup where one is given
pub fn last_done<K: Kind>(
    of: &Read<'_>,
    kind: K,
    file: Option<&str>,
) -> Result<Option<Result<Run<K>, Unsound>>, StoreError> {
    Ok(find(
        of,
        "state = 'done' AND kind = ?1 AND (?2 IS NULL OR file = ?2) ORDER BY id DESC LIMIT 1",
        params![kind.text(), file],
    )?
    .pop())
}

/// The checks of backups that are done, oldest first: a backup's last is how it stands
pub fn checks(of: &Read<'_>) -> Result<Runs<BackupKind>, StoreError> {
    find(of, "state = 'done' AND kind = 'check' ORDER BY id", [])
}

/// Whether a run of the kind was asked for after `since`. Only a whole number says when one was
pub fn asked_since<K: Kind>(of: &Read<'_>, kind: K, since: i64) -> Result<bool, StoreError> {
    let sql = format!(
        "SELECT EXISTS(SELECT 1 FROM {} WHERE kind = ?1 AND typeof(created) = 'integer' AND created > ?2)",
        K::NAME
    );
    Ok(of
        .db
        .query_row(&sql, params![kind.text(), since], |row| row.get(0))?)
}

/// The off-site runs that are done and have a result, newest first
pub fn results(of: &Read<'_>) -> Result<Runs<OffsiteKind>, StoreError> {
    find(
        of,
        "state = 'done' AND result IS NOT NULL ORDER BY id DESC",
        [],
    )
}

/// The off-site runs, ended or not, whose result has that key somewhere in it, oldest first
pub fn noting(of: &Read<'_>, note: Note) -> Result<Runs<OffsiteKind>, StoreError> {
    let key = match note {
        Note::Sent => "%\"sent\"%",
        Note::Retired => "%\"retired\"%",
    };
    find(of, "result LIKE ?1 ORDER BY id", [key])
}

/// Asks for a run and returns its number; none, and nothing asked, where one waits or is under way
pub fn ask<K: Kind>(
    into: &Write<'_>,
    ask: &Ask<'_, K>,
    now: i64,
) -> Result<Option<RunId<K>>, StoreError> {
    if is_busy::<K>(into)? {
        return Ok(None);
    }
    let db = into.db()?;
    let id: i64 = db.query_row(
        &format!(
            "INSERT INTO {}(kind, origin, state, file, created_by, created_name, created)
                 VALUES(?1, ?2, 'queued', ?3, ?4, ?5, ?6) RETURNING id",
            K::NAME
        ),
        params![
            ask.kind.text(),
            ask.origin.as_str(),
            ask.file,
            ask.by.map(|user| user.0),
            ask.by_name,
            now
        ],
        |row| row.get(0),
    )?;
    db.execute(
        &format!("DELETE FROM {} WHERE id <= ?1", K::NAME),
        [id.saturating_sub(KEPT)],
    )?;
    Ok(Some(RunId::new(id)))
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
    let taken = one::<K>(
        into,
        "state = 'running', started = ?2 WHERE id = ?1 AND state = 'queued'",
        [id.number, now],
    )?;
    if !taken {
        return Ok(None);
    }
    let found = find(into, "id = ?1", [id.number])?.pop();
    if matches!(found, Some(Err(_))) {
        fail(into, id, unreadable, now)?;
    }
    Ok(found)
}

/// Names the backup that the run makes or sends; with a stage, the run is at that one. Save it before the database is
/// copied
pub fn name_file<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    file: &str,
    stage: Option<&str>,
) -> Result<bool, StoreError> {
    one::<K>(
        into,
        "file = ?2, stage = IFNULL(?3, stage) WHERE id = ?1",
        params![id.number, file, stage],
    )
}

/// The run is at this stage, and how much of it is done, of how much
pub fn step<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    stage: &str,
    at: Option<(i64, i64)>,
) -> Result<bool, StoreError> {
    let (done, total) = at.unzip();
    one::<K>(
        into,
        "stage = ?2, done = ?3, total = ?4 WHERE id = ?1",
        params![id.number, stage, done, total],
    )
}

/// Notes a result of an off-site run that is still under way, or takes it away: it stays where the run fails. Save it
/// before an envelope it notes is sent
pub fn note(
    into: &Write<'_>,
    id: RunId<OffsiteKind>,
    result: Option<&str>,
) -> Result<bool, StoreError> {
    one::<OffsiteKind>(
        into,
        "result = ?2 WHERE id = ?1",
        params![id.number, result],
    )
}

/// The run did what it was asked
pub fn finish<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    end: &End<'_>,
    now: i64,
) -> Result<bool, StoreError> {
    let ended = one::<K>(
        into,
        "state = 'done', stage = NULL, ok = ?2, message = ?3, result = ?4, finished = ?5 WHERE id = ?1",
        params![id.number, end.ok, end.message, end.result, now],
    )?;
    if let (Some(size), "size") = (end.size, K::SIZE) {
        one::<K>(into, "size = ?2 WHERE id = ?1", [id.number, size])?;
    }
    Ok(ended)
}

/// The run under way failed, for the reason given; says whether it was under way
pub fn fail<K: Kind>(
    into: &Write<'_>,
    id: RunId<K>,
    message: &str,
    now: i64,
) -> Result<bool, StoreError> {
    let sets = format!(
        "state = 'failed', stage = {}, message = ?2, finished = ?3 WHERE id = ?1 AND state = 'running'",
        K::FAILED_STAGE
    );
    one::<K>(into, &sets, params![id.number, message, now])
}

/// Puts an off-site run that an update stopped back among those that wait, as it was asked for; its result stays. Says
/// whether it was under way
pub fn requeue(into: &Write<'_>, id: RunId<OffsiteKind>) -> Result<bool, StoreError> {
    one::<OffsiteKind>(
        into,
        "state = 'queued', stage = NULL, done = NULL, total = NULL, started = NULL
             WHERE id = ?1 AND state = 'running'",
        [id.number],
    )
}

/// Ends the runs that wait, of that origin or of any: the update they were for is over, or off-site copies are turned
/// off. Says how many
pub fn fail_queued<K: Kind>(
    into: &Write<'_>,
    origin: Option<Origin>,
    message: &str,
    now: i64,
) -> Result<usize, StoreError> {
    let sql = format!(
        "UPDATE {} SET state = 'failed', message = ?2, finished = ?3
             WHERE state = 'queued' AND (?1 IS NULL OR origin = ?1)",
        K::NAME
    );
    let origin = origin.map(Origin::as_str);
    Ok(into.db()?.execute(&sql, params![origin, message, now])?)
}

/// Marks what a stop left of the backups and checks, as the server starts (`backup_jobs.recover`): a backup whose file
/// is there is done, as it has its name only once it is whole, and anything else failed. `size` is asked for the size of
/// the backup of a name, none where it isn't one that is there
pub fn mark_left_backups(
    into: &Write<'_>,
    now: i64,
    mut size: impl FnMut(&str) -> Option<i64>,
) -> Result<Left, StoreError> {
    let sql =
        "SELECT id, kind, file FROM backup_runs WHERE state IN ('queued', 'running') ORDER BY id";
    let runs = each(into, sql, [], |row| {
        let mut cells = Cells::new(BackupKind::NAME, row);
        let id: i64 = cells.next("id")?;
        let kind = name_of(&mut cells, BackupKind::NAME, "kind", BackupKind::named)?;
        Ok((id, kind, cells.next::<Option<String>>("file")?))
    })?;
    let mut left = Left::default();
    for run in runs {
        let (id, whole) = match run {
            Ok((id, BackupKind::Backup, Some(file))) => (id, size(&file)),
            Ok((id, ..)) => (id, None),
            Err(unsound) => {
                let id = unsound.id;
                left.unread.push(unsound);
                (id, None)
            }
        };
        if let Some(size) = whole {
            one::<BackupKind>(
                into,
                "state = 'done', size = ?2, stage = NULL, finished = IFNULL(finished, ?3) WHERE id = ?1",
                [id, size, now],
            )?;
            left.finished += 1;
        } else {
            one::<BackupKind>(
                into,
                "state = 'failed', stage = NULL, message = ?2, finished = ?3 WHERE id = ?1",
                params![id, BACKUP_INTERRUPTED, now],
            )?;
            left.failed += 1;
        }
    }
    Ok(left)
}

/// Marks the off-site runs a stop left as failed, as the server starts (`offsite_jobs.recover`), and says how many
pub fn mark_left_offsite(into: &Write<'_>, now: i64) -> Result<usize, StoreError> {
    Ok(into.db()?.execute(
        "UPDATE offsite_runs SET state = 'failed', stage = NULL, message = ?1, finished = ?2
             WHERE state IN ('queued', 'running')",
        params![OFFSITE_INTERRUPTED, now],
    )?)
}

/// The hosts contacted, each by what for and for whom, with when and how often (`outside.py`)
pub mod contacts {
    use rusqlite::{Row, params};

    use super::{Unsound, each};
    use crate::error::StoreError;
    use crate::rows::sharing::unsaid;
    use crate::rows::{Cells, ProfileId};
    use crate::sealed::{Place, Sealed};
    use crate::tx::{Read, Write};

    const TABLE: &str = "outside_contacts";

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

    fn read(row: &Row<'_>) -> Result<Contact, StoreError> {
        let mut cells = Cells::new(TABLE, row);
        Ok(Contact {
            id: cells.next("id")?,
            profile: cells.next::<Option<i64>>("profile_id")?.map(ProfileId),
            purpose: cells.next("purpose")?,
            host: cells.next("host")?,
            first: cells.next("first")?,
            last: cells.next("last")?,
            count: cells.next("count")?,
        })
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
        let (db, column) = (into.db()?, "host");
        let profile = profile.map(|profile| profile.0);
        let sql = "SELECT id, host FROM outside_contacts WHERE profile_id IS ?1 AND purpose = ?2 ORDER BY id";
        let mut statement = db.prepare(sql)?;
        let mut rows = statement.query(params![profile, purpose])?;
        let mut unread = Vec::new();
        while let Some(row) = rows.next()? {
            let mut cells = Cells::new(TABLE, row);
            let (id, held): (_, Sealed<String>) = (cells.next("id")?, cells.next(column)?);
            match into.open(&held) {
                Ok(held) if held == host => {
                    db.execute(
                        "UPDATE outside_contacts SET last = ?2, count = count + 1 WHERE id = ?1",
                        [id, now],
                    )?;
                    return Ok(Noted { id, unread });
                }
                Ok(_) => {}
                Err(_) => unread.push(Unsound {
                    id,
                    error: StoreError::Body {
                        table: TABLE,
                        column,
                    },
                }),
            }
        }
        let place = Place {
            table: TABLE,
            column,
        };
        let sealed = Sealed::seal_at(place, into.keys.current(), &host.to_owned())?;
        let id = db.query_row(
            "INSERT INTO outside_contacts(profile_id, purpose, host, first, last) VALUES(?1, ?2, ?3, ?4, ?4)
                 RETURNING id",
            params![profile, purpose, sealed.stored(), now],
            |row| row.get(0),
        )?;
        Ok(Noted { id, unread })
    }

    /// The last contacted first, and one whose time can't be read before these; of one time, by number
    type Ordered = Vec<((Option<i64>, i64), Result<Contact, Unsound>)>;

    fn find(of: &Read<'_>, held: &str, whose: Option<i64>) -> Result<Ordered, StoreError> {
        let sql = format!(
            "SELECT id, profile_id, purpose, host, first, last, count FROM outside_contacts WHERE {held} ORDER BY id"
        );
        let found = each(of, &sql, [whose], |row| {
            let last = row.get::<_, i64>(5).ok().map(i64::saturating_neg); // weakened: `read` says that it can't be
            let id = row.get(0)?;
            let contact = read(row).map_err(|error| Unsound { id, error });
            Ok(((last, id), contact))
        })?;
        found
            .into_iter()
            .map(|one| one.map_err(|unsound| unsound.error))
            .collect()
    }

    fn sorted(mut found: Ordered) -> Vec<Result<Contact, Unsound>> {
        found.sort_by_key(|(at, _)| *at);
        found.into_iter().map(|(_, contact)| contact).collect()
    }

    /// Every contact, the install's own and each profile's, the last contacted first: for an admin
    pub fn all(of: &Read<'_>) -> Result<Vec<Result<Contact, Unsound>>, StoreError> {
        Ok(sorted(find(of, "?1 IS NULL", None)?))
    }

    /// The contacts for these profiles and no other, the last contacted first
    pub fn of_profiles(
        of: &Read<'_>,
        profiles: &[ProfileId],
    ) -> Result<Vec<Result<Contact, Unsound>>, StoreError> {
        let mut found = Vec::new();
        for profile in profiles {
            found.extend(find(of, "profile_id = ?1", Some(profile.0))?);
        }
        Ok(sorted(found))
    }

    /// How many there are
    pub fn count(of: &Read<'_>) -> Result<i64, StoreError> {
        Ok(of
            .db
            .query_row("SELECT COUNT(*) FROM outside_contacts", [], |row| {
                row.get(0)
            })?)
    }

    /// Removes them all, for [`crate::activity::clear_outside`], which removes their lines with them
    pub(crate) fn clear(from: &Write<'_>) -> Result<usize, StoreError> {
        Ok(from.db()?.execute("DELETE FROM outside_contacts", [])?)
    }
}
