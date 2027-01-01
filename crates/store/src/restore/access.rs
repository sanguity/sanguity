//! What today keeps in a restore: who may get in, and how, is as it is now, and the records are the backup's
//! (`backup._keep_access`). The lists are 0.4.2's, held to `server/backup.py` by a test

use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsStr;
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};

use pycompat::json::{Object, Value};
use rusqlite::types::{Value as Cell, ValueRef};
use rusqlite::{Connection, OptionalExtension, ffi, params};
use vault::key::Keyring;

use crate::backup::check::Problem;
use crate::backup::names::is_slot;
use crate::backup::read::{self, Limits};
use crate::backup::{Now, Shown, manifest};
use crate::error::StoreError;
use crate::gate;
use crate::meta::{opened_mark, sealed_mark};
use crate::open;
use crate::restore::RestoreError;
use crate::rows::flag_columns;
use crate::schema;
use crate::sealed::{key_of, open_text};

/// Taken whole from today's database, for the profiles that are the same ones and the accounts kept
pub const ACCESS_TABLES: &[&str] = &[
    "devices",
    "recovery_codes",
    "passkeys",
    "signin_failures",
    "memberships",
    "share_links",
    "calendar_feeds",
    "oidc_identities",
    "notify_topics",
    "notify_optins",
    "notify_sent",
    "latest_seen",
    "news_seen",
];

/// What was sent to the off-site storage and asked of it: today's, whole
pub const OFFSITE_TABLES: &[&str] = &["offsite_copies", "offsite_runs"];

/// Tables of which today's database changes some rows or columns, each by a rule of its own
pub const MERGED_TABLES: &[&str] = &[
    "users",
    "settings",
    "meta",
    "activity",
    "update_runs",
    "connections",
    "smart_clients",
    "sessions",
    "connect_pending",
    "visit_prep_items",
    "profiles",
    "sqlite_sequence",
];

/// The records and the install's history: the backup's, as they are. A new table goes here or above
pub const BACKUP_TABLES: &[&str] = &[
    "documents",
    "results",
    "upload_files",
    "import_undos",
    "sync_changes",
    "outside_contacts",
    "sync_removed",
    "cost_marks",
    "imports",
    "uploads",
    "jobs",
    "events",
    "series",
    "labmaps",
    "same_results",
    "journal",
    "journal_photos",
    "med_reminders",
    "med_doses",
    "sync_skipped",
    "med_entries",
    "labmap_changes",
    "journal_spots",
    "cost_plans",
    "cost_bills",
    "family_entries",
    "insurance_plans",
    "followups",
    "records_requests",
    "document_text",
    "doc_catalog",
    "doc_tags",
    "doc_links",
    "visit_preps",
    "med_supply",
    "look_marks",
    "csv_maps",
    "edits",
    "doc_rules",
    "claim_appeals",
    "backup_runs",
    "unit_choices",
];

/// A trigger, its table, the access table, and the columns that match them
pub type Deletes = (
    &'static str,
    &'static str,
    &'static str,
    &'static [(&'static str, &'static str)],
);

/// Records a trigger deletes with an access row: the trigger, its table, the access table, and the columns that match
/// them, a record's and the access row's
pub const WITH_ACCESS_TRIGGERS: &[Deletes] = &[(
    "visit_prep_items_unshared",
    "visit_prep_items",
    "memberships",
    &[("profile_id", "profile_id"), ("private_to", "user_id")],
)];

/// A connection's place in what it pulled, which goes with the records
pub const PULLED: &[&str] = &[
    "cursor",
    "pending_cursor",
    "first_job",
    "last_sync",
    "report",
    "attach_bytes",
];

/// A profile's cycle tracking, in `settings`
pub const CYCLE: &str = "_cycle";
/// A profile's settings that are today's: its phone upload secret, its cycle tracking
pub const ACCESS_SETTINGS: &[&str] = &["_watch.receiver", CYCLE];
/// The install's two-factor rule, first-time setup's code and the sign-in provider
pub const ACCESS_META: &[&str] = &[
    "require_2fa",
    "setup_code",
    "oidc",
    "oidc.secret",
    "oidc.secret_env",
    "oidc.auth_time",
];
/// The meta row of the slots the receiver is asked to delete, of deleted profiles (`watch_keys.DELETED`)
pub(crate) const DELETED: &str = "watch_deleted";
/// Marks that are today's in Rust's own restore, where 0.4.2 takes the backup's
pub const OUR_META: &[&str] = &["notify.topics_origin"];
/// The install's own secrets and marks that are today's
pub const INSTALL_META: &[&str] = &[
    "backup.schedule",
    "backup.keep",
    "notify.token",
    "notify.token_env",
    "outside.proxy_password",
    "outside.proxy_password_env",
    "offsite.envelopes",
    "offsite.lockMost",
    "offsite.secret",
    "offsite.recovery",
    "offsite.keys",
    "offsite.hostkey",
    "offsite.uid",
];
/// An update's freeze and the went-back notice dismissed
pub const UPDATE_META: &[&str] = &["update.freeze", "update.dismissed"];
/// The install's one phone secret, retired for good: kept retired either way
pub const RETIRED: &str = "watch_legacy_retired";
/// The sealed note of the profiles whose cycle records are to go (`cycle_tracking.RESTORED`)
pub const CYCLE_NOTE: &str = "cycle_restored";

/// Why nothing of today's was kept
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    /// The folder has no database, or this is the way back from an update
    NoDatabase,
    /// Today's database is damaged, or holds nothing
    Unreadable,
    /// Today's database is another install's
    AnotherInstall,
}

/// The install's settings that were taken from the backup, where today's weren't kept: named, never said
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Taken {
    /// The keys of the settings saved for the whole install, in the order they were saved
    pub settings: Vec<Shown>,
    pub proxy_password: bool,
    pub offsite_signin: bool,
    pub offsite_keys: bool,
    pub offsite_host_key: bool,
    /// The backup schedule and how many backups it keeps, where the backup had something of its own saved
    pub backup_schedule: Option<(&'static str, u64)>,
}

/// A profile, by its number and name
#[derive(Clone, PartialEq, Eq)]
pub struct Profile {
    pub id: i64,
    pub name: Shown,
}

impl fmt::Debug for Profile {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Profile {}", self.id)
    }
}

/// The name today's database, a copy of it, is attached under
const NOW: &str = "now";
/// How many backups the schedule keeps where nothing says (`backup_jobs.KEEP_DEFAULT`)
const KEEP_DEFAULT: u64 = 14;
const SCHEDULES: [&str; 3] = ["off", "daily", "weekly"];
/// The same profiles in the backup as today, by number and identity
const KEPT: &str = "temp.kept_profiles";
const IN_KEPT: &str = " WHERE profile_id IN (SELECT id FROM temp.kept_profiles)";
/// The install's own rows of `settings` (`settings.INSTALL_ROWS`)
const INSTALL_ROWS: &str = "profile_id IS NULL AND user_id IS NULL";

/// What today's database is to a restore
pub(crate) enum Today {
    /// This install's, whole, and attached as `now`
    Settled,
    /// There is none
    None,
    /// It is damaged, or holds no tables
    Unreadable,
    /// Its pepper isn't the backup's, or it has no accounts
    AnotherInstall,
}

impl Today {
    /// Why nothing of today's access is kept; none where it is
    pub(crate) fn why(&self, going_back: bool) -> Option<Why> {
        match self {
            Self::Settled if going_back => Some(Why::NoDatabase),
            Self::Settled => None,
            Self::None => Some(Why::NoDatabase),
            Self::Unreadable => Some(Why::Unreadable),
            Self::AnotherInstall => Some(Why::AnotherInstall),
        }
    }
}

/// The backup's database as a restore makes it ready, open to be written, with what opens it
pub(crate) struct Ready<'a> {
    pub(crate) db: &'a Connection,
    pub(crate) ring: &'a Keyring,
    pub(crate) now: Now,
    /// The data folder, with its links followed and not
    pub(crate) data: Vec<PathBuf>,
}

/// What of today's a restore kept, and what is left to do with the files
#[derive(Debug, Clone, Default)]
pub(crate) struct Kept {
    pub(crate) kept: bool,
    pub(crate) why: Option<Why>,
    pub(crate) sessions: u64,
    pub(crate) offsite_phrase: bool,
    pub(crate) back: Vec<Profile>,
    pub(crate) gone: Vec<Profile>,
    pub(crate) other: Vec<(Profile, Profile)>,
    pub(crate) cycle: Vec<i64>,
    pub(crate) carried: u64,
    pub(crate) run: Option<Shown>,
    pub(crate) left_out: Option<u64>,
    pub(crate) watch_removed: Vec<i64>,
    pub(crate) taken: Taken,
    /// Connections that are disconnected, by profile and number: the files of what they read go
    pub(crate) stores: Vec<(i64, i64)>,
    /// The receiver's slots that are another profile's today than in the backup, to be set aside
    pub(crate) slots: Vec<String>,
}

/// What a failure while today's rows are put in says: of the rows, or of the disk
fn refused(error: StoreError) -> RestoreError {
    match error {
        StoreError::Constraint | StoreError::Damaged => RestoreError::TodaysRows,
        StoreError::Sql { code } if code & 0xff == ffi::SQLITE_TOOBIG => RestoreError::TodaysRows,
        error => error.into(),
    }
}

fn quoted(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}

/// A table's columns in `schema`, none where it has no such table
fn columns(db: &Connection, schema: &str, table: &str) -> Result<Vec<String>, StoreError> {
    let sql = format!("PRAGMA {schema}.table_info({})", quoted(table));
    let mut statement = db.prepare(&sql)?;
    let found = statement.query_map([], |row| row.get(1))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// Both databases, and the tables today's has
struct Both<'r, 'a> {
    ready: &'r Ready<'a>,
    db: &'r Connection,
    now: BTreeSet<String>,
}

impl Both<'_, '_> {
    /// The columns a table has in both, but for those `but`
    fn shared(&self, table: &str, but: &[&str]) -> Result<Vec<String>, StoreError> {
        let theirs = columns(self.db, NOW, table)?;
        let mut ours = columns(self.db, "main", table)?;
        ours.retain(|column| theirs.contains(column) && !but.contains(&column.as_str()));
        Ok(ours)
    }

    fn run(&self, sql: &str) -> Result<usize, StoreError> {
        Ok(self.db.execute(sql, [])?)
    }

    /// Today's rows of a table into the backup's, the columns both have (`backup._copy`)
    fn copy(&self, table: &str, rows: &str, but: &[&str]) -> Result<(), StoreError> {
        let columns: Vec<String> = self.shared(table, but)?.iter().map(|c| quoted(c)).collect();
        if !columns.is_empty() {
            let (columns, table) = (columns.join(", "), quoted(table));
            self.run(&format!(
                "INSERT INTO main.{table}({columns}) SELECT {columns} FROM now.{table} NOT INDEXED {rows}"
            ))?;
        }
        Ok(())
    }

    /// A table as it is today, its rows matched by number and `key`: gone since, deleted; there both, today's; new
    /// since, added (`backup._merge`)
    fn merge(&self, table: &str, key: &str) -> Result<(), StoreError> {
        let name = quoted(table);
        if !self.now.contains(table) {
            self.run(&format!("DELETE FROM main.{name}"))?;
            return Ok(());
        }
        let key = quoted(key);
        self.run(&format!(
            "DELETE FROM main.{name} WHERE NOT EXISTS(SELECT 1 FROM now.{name} AS n NOT INDEXED \
             WHERE n.id = {name}.id AND n.{key} = {name}.{key})"
        ))?;
        let set: Vec<String> = self
            .shared(table, &["id"])?
            .iter()
            .map(|column| {
                let column = quoted(column);
                format!(
                    "{column} = (SELECT n.{column} FROM now.{name} AS n NOT INDEXED WHERE n.id = {name}.id)"
                )
            })
            .collect();
        if !set.is_empty() {
            self.run(&format!("UPDATE main.{name} SET {}", set.join(", ")))?;
        }
        let new = format!(" WHERE id NOT IN (SELECT id FROM main.{name})");
        self.copy(table, &new, &[])
    }

    /// The profiles that are the same today as in the backup: the same number and the same identity
    fn same_profiles(&self) -> Result<(), StoreError> {
        self.run(&format!("CREATE TABLE {KEPT}(id INTEGER PRIMARY KEY)"))?;
        if self.now.contains("profiles") {
            let theirs = match columns(self.db, NOW, "profiles")?
                .iter()
                .any(|c| c == "uid")
            {
                true => "n.uid",
                false => "'p' || n.id || '.' || n.created",
            };
            self.run(&format!(
                "INSERT INTO {KEPT}(id) SELECT p.id FROM main.profiles AS p JOIN now.profiles AS n NOT INDEXED \
                 ON n.id = p.id AND {theirs} = p.uid"
            ))?;
        }
        Ok(())
    }

    /// The vendors' apps and each connection's sign-in as they are today; what a connection pulled goes with the records
    fn sources(&self) -> Result<(), StoreError> {
        self.merge("smart_clients", "issuer")?;
        let gone = "state='disconnected', secret=NULL, patient=NULL, expires=NULL, next_sync=NULL, \
                    pending_cursor=NULL, disconnected=COALESCE(disconnected, ?1)";
        if !self.now.contains("connections") {
            let sql = format!("UPDATE main.connections SET {gone}");
            self.db.execute(&sql, [self.ready.now.at])?;
            return Ok(());
        }
        let same = format!(
            "SELECT 1 FROM now.connections AS n NOT INDEXED WHERE n.id = connections.id \
             AND n.profile_id = connections.profile_id AND connections.profile_id IN (SELECT id FROM {KEPT})"
        );
        let mut but = vec!["id", "profile_id"];
        but.extend(PULLED);
        let set: Vec<String> = self
            .shared("connections", &but)?
            .iter()
            .map(|column| {
                let column = quoted(column);
                format!(
                    "{column} = (SELECT n.{column} FROM now.connections AS n NOT INDEXED WHERE n.id = connections.id)"
                )
            })
            .collect();
        if !set.is_empty() {
            let set = set.join(", ");
            self.run(&format!(
                "UPDATE main.connections SET {set} WHERE EXISTS({same})"
            ))?;
        }
        let sql = format!("UPDATE main.connections SET {gone} WHERE NOT EXISTS({same})");
        self.db.execute(&sql, [self.ready.now.at])?;
        // connected since: nothing pulled, so it pulls from the start
        self.run("CREATE TABLE temp.ours AS SELECT id FROM main.connections")?;
        let new = format!(
            " WHERE id NOT IN (SELECT id FROM temp.ours) AND profile_id IN (SELECT id FROM {KEPT})"
        );
        self.copy("connections", &new, PULLED)
    }

    /// A profile's cycle tracking settings, those that can't be read as `None`
    fn cycle_settings(
        &self,
        schema: &str,
        rows: &str,
    ) -> Result<Vec<(i64, Option<Value>)>, StoreError> {
        let sql = format!(
            "SELECT profile_id, sealed FROM {schema}.settings NOT INDEXED WHERE key = ?1 AND user_id IS NULL \
             AND profile_id IS NOT NULL{rows}"
        );
        let mut statement = self.db.prepare(&sql)?;
        let mut found = statement.query([CYCLE])?;
        let mut settings = Vec::new();
        while let Some(row) = found.next()? {
            settings.push((row.get(0)?, said(self.ready.ring, row.get_ref(1)?)));
        }
        Ok(settings)
    }

    /// The profiles whose cycle records the backup holds and today's tracking doesn't keep (`backup._cycle_gone`)
    fn cycle_gone(&self) -> Result<Vec<i64>, StoreError> {
        let then = self.cycle_settings("main", "")?;
        let now = match self.now.contains("settings") {
            true => {
                self.cycle_settings(NOW, &format!(" AND profile_id IN (SELECT id FROM {KEPT})"))?
            }
            false => Vec::new(),
        };
        let gone: BTreeSet<i64> = then
            .iter()
            .filter(|(_, was)| was.as_ref().is_none_or(|was| truthy(value_of(was, "on"))))
            .filter(|(profile, was)| {
                let is = now.iter().find(|(of, _)| of == profile);
                !is.and_then(|(_, is)| is.as_ref())
                    .is_some_and(|is| keeps(was.as_ref(), is))
            })
            .map(|(profile, _)| *profile)
            .collect();
        Ok(gone.into_iter().collect())
    }

    /// Notes, sealed, the profiles whose cycle records are to go, for this restore's last write or a later start
    fn note_cycle(&self, profiles: &[i64]) -> Result<(), RestoreError> {
        self.db
            .execute("DELETE FROM main.meta WHERE k = ?1", [CYCLE_NOTE])
            .map_err(StoreError::from)?;
        if !profiles.is_empty() {
            let numbers: Vec<String> = profiles.iter().map(i64::to_string).collect();
            let text = format!("[{}]", numbers.join(", "));
            let sealed = sealed_mark(self.ready.ring, &text)?;
            self.db
                .execute(
                    "INSERT INTO main.meta(k, v) VALUES(?1, ?2)",
                    [CYCLE_NOTE, &sealed],
                )
                .map_err(StoreError::from)?;
        }
        Ok(())
    }

    /// The tables taken whole, with the records a trigger would delete as their rows are replaced set aside and put
    /// back where the access still is
    fn access(&self) -> Result<(), StoreError> {
        for (_, records, _, _) in WITH_ACCESS_TRIGGERS {
            let (records, aside) = (quoted(records), quoted(&format!("aside_{records}")));
            self.run(&format!(
                "CREATE TABLE temp.{aside} AS SELECT * FROM main.{records}"
            ))?;
        }
        for table in ACCESS_TABLES {
            self.run(&format!("DELETE FROM main.{}", quoted(table)))?;
            if self.now.contains(*table) {
                let of_profiles = columns(self.db, "main", table)?
                    .iter()
                    .any(|c| c == "profile_id");
                self.copy(table, if of_profiles { IN_KEPT } else { "" }, &[])?;
            }
        }
        for (_, records, access, held) in WITH_ACCESS_TRIGGERS {
            let matched: Vec<String> = held
                .iter()
                .map(|(record, access)| format!("a.{} = s.{}", quoted(access), quoted(record)))
                .collect();
            let (matched, access) = (matched.join(" AND "), quoted(access));
            let (records, aside) = (quoted(records), quoted(&format!("aside_{records}")));
            self.run(&format!(
                "INSERT OR IGNORE INTO main.{records} SELECT * FROM temp.{aside} AS s \
                 WHERE EXISTS(SELECT 1 FROM main.{access} AS a WHERE {matched})"
            ))?;
            self.run(&format!("DROP TABLE temp.{aside}"))?;
        }
        Ok(())
    }

    /// The profiles' settings that are today's, and the install's own
    fn settings(&self) -> Result<(), StoreError> {
        let keys: Vec<String> = ACCESS_SETTINGS
            .iter()
            .map(|key| format!("'{key}'"))
            .collect();
        let held = format!("key IN ({}) AND user_id IS NULL", keys.join(", "));
        // each lot in turn, as 0.4.2 has them: the rows get the numbers it gives them
        let lots = [
            (held.as_str(), format!("{IN_KEPT} AND {held}")),
            (INSTALL_ROWS, format!(" WHERE {INSTALL_ROWS}")),
        ];
        for (gone, theirs) in lots {
            self.run(&format!("DELETE FROM main.settings WHERE {gone}"))?;
            if self.now.contains("settings") {
                self.copy("settings", &theirs, &["id"])?;
            }
        }
        Ok(())
    }

    fn meta(&self) -> Result<(), StoreError> {
        let retired: bool = self.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM now.meta NOT INDEXED WHERE k = ?1)",
            [RETIRED],
            |row| row.get(0),
        )?;
        let marks = [ACCESS_META, INSTALL_META, UPDATE_META, OUR_META];
        let marks = marks.iter().flat_map(|marks| marks.iter().copied());
        for key in marks.chain(retired.then_some(RETIRED)) {
            self.db
                .execute("DELETE FROM main.meta WHERE k = ?1", [key])?;
            self.db.execute(
                "INSERT INTO main.meta(k, v) SELECT k, v FROM now.meta NOT INDEXED WHERE k = ?1",
                [key],
            )?;
        }
        Ok(())
    }

    /// Each line of today's activity after `last` into the backup's, by itself. An error, with no line in, where what
    /// that takes can't be asked of today's tables
    fn lines(&self, last: i64, kept: &mut Kept) -> Result<(), StoreError> {
        self.same_profiles()?;
        if !self.now.contains("activity") {
            return Ok(());
        }
        let columns = self.shared("activity", &[])?;
        if !columns.iter().any(|c| c == "id") {
            return Ok(());
        }
        // compared before any line goes in, so that none can end under another account
        self.run(
            "CREATE TABLE temp.renamed AS SELECT m.id FROM main.users AS m JOIN now.users AS n NOT INDEXED \
             ON n.id = m.id WHERE n.username <> m.username COLLATE NOCASE",
        )?;
        let since = format!(
            "FROM now.activity NOT INDEXED WHERE id > ?1 \
             AND (profile_id IS NULL OR profile_id IN (SELECT id FROM {KEPT}))"
        );
        let sealed = match columns.iter().any(|c| c == "detail") {
            true => "detail",
            false => "NULL",
        };
        let accounts = "SELECT id FROM main.users WHERE id NOT IN (SELECT id FROM temp.renamed)";
        let (names, picks) = Self::picks(&columns, "actor_id", accounts);
        let mut one = self.db.prepare(&format!(
            "INSERT INTO main.activity({names}) SELECT {picks} FROM now.activity NOT INDEXED WHERE id = ?1"
        ))?;
        let mut all = self
            .db
            .prepare(&format!("SELECT id, {sealed} {since} ORDER BY id"))?;
        let mut found = all.query([last])?;
        loop {
            let row = match found.next() {
                Ok(Some(row)) => row,
                Ok(None) => break,
                // what can't be gone through is left behind too
                Err(error) => {
                    let error = StoreError::from(error);
                    if !left_behind(&error) {
                        return Err(error);
                    }
                    break;
                }
            };
            let id = match row.get_ref(0)? {
                ValueRef::Integer(id) if id <= schema::MOST => id,
                _ => continue,
            };
            // one under a key that isn't there would keep the next start from the folder
            let lost = row.get_ref(1)?.as_str().ok().and_then(key_of); // weakened: what is no text is under no key
            if lost.is_some_and(|key| self.ready.ring.get(key).next().is_none()) {
                continue;
            }
            match one.execute([id]) {
                Ok(_) => kept.carried = kept.carried.saturating_add(1),
                Err(error) => {
                    let error = StoreError::from(error);
                    if !left_behind(&error) {
                        return Err(error);
                    }
                }
            }
        }
        Ok(())
    }

    /// How many of today's lines that were to come along, an account's and the same profiles', the backup's database
    /// doesn't have; none where they can't be counted
    fn left_out(&self) -> Result<Option<u64>, StoreError> {
        if !self.now.contains("activity") {
            return Ok(Some(0));
        }
        let sql = format!(
            "SELECT COUNT(*) FROM now.activity AS n NOT INDEXED \
             WHERE (n.profile_id IS NULL OR n.profile_id IN (SELECT id FROM {KEPT})) \
             AND NOT EXISTS(SELECT 1 FROM main.activity AS a WHERE a.id = n.id AND a.at = n.at \
             AND a.action = n.action AND a.profile_id IS n.profile_id)"
        );
        match self.db.query_row(&sql, [], |row| row.get::<_, i64>(0)) {
            Ok(count) => Ok(Some(count.unsigned_abs())),
            Err(error) => {
                let error = StoreError::from(error);
                match left_behind(&error) {
                    true => Ok(None),
                    false => Err(error),
                }
            }
        }
    }

    /// The names of `columns`, and what is read for each: an account that isn't among `accounts` is named by none
    fn picks(columns: &[String], account: &str, accounts: &str) -> (String, String) {
        let picks: Vec<String> = columns
            .iter()
            .map(|column| {
                let quoted = quoted(column);
                match column == account {
                    true => format!("CASE WHEN {quoted} IN ({accounts}) THEN {quoted} END"),
                    false => quoted,
                }
            })
            .collect();
        let names: Vec<String> = columns.iter().map(|c| quoted(c)).collect();
        (names.join(", "), picks.join(", "))
    }

    /// Today's rows of a table of history, the account one names none where it isn't there now
    fn history(&self, table: &str, account: &str, rows: &str) -> Result<usize, StoreError> {
        let columns = self.shared(table, &[])?;
        let (names, picks) = Self::picks(&columns, account, "SELECT id FROM main.users");
        let table = quoted(table);
        self.run(&format!(
            "INSERT INTO main.{table}({names}) SELECT {picks} FROM now.{table} NOT INDEXED {rows} ORDER BY id"
        ))
    }

    /// Today's activity since the backup's last entry: an account's and the same profiles' only
    fn activity(&self) -> Result<u64, StoreError> {
        if !self.now.contains("activity")
            || !self.shared("activity", &[])?.iter().any(|c| c == "id")
        {
            return Ok(0);
        }
        let since = format!(
            " WHERE id > (SELECT IFNULL(MAX(id), 0) FROM main.activity) \
             AND (profile_id IS NULL OR profile_id IN (SELECT id FROM {KEPT}))"
        );
        Ok(self.history("activity", "actor_id", &since)? as u64)
    }

    /// Each count of numbers given out is the higher of the two
    fn counts(&self) -> Result<(), StoreError> {
        if !self.now.contains("sqlite_sequence") {
            return Ok(());
        }
        let known = "(SELECT name FROM main.sqlite_master WHERE type = 'table')";
        self.run(&format!(
            "UPDATE main.sqlite_sequence SET seq = MAX(seq, IFNULL((SELECT MAX(n.seq) FROM now.sqlite_sequence AS n \
             NOT INDEXED WHERE n.name = sqlite_sequence.name), seq)) WHERE name IN {known}"
        ))?;
        self.run(&format!(
            "INSERT INTO main.sqlite_sequence(name, seq) SELECT name, MAX(seq) FROM now.sqlite_sequence NOT INDEXED \
             WHERE name IN {known} AND name NOT IN (SELECT name FROM main.sqlite_sequence) GROUP BY name"
        ))?;
        Ok(())
    }

    fn profiles(&self, sql: &str) -> Result<Vec<Profile>, StoreError> {
        let mut statement = self.db.prepare(sql)?;
        let mut found = statement.query([])?;
        let mut profiles = Vec::new();
        while let Some(row) = found.next()? {
            profiles.push(profile(row.get(0)?, row.get_ref(1)?));
        }
        Ok(profiles)
    }

    /// The profiles deleted since, those made since, and the numbers that are another profile's today
    fn told(&self, kept: &mut Kept) -> Result<(), StoreError> {
        if !self.now.contains("profiles") {
            return Ok(());
        }
        kept.back = self.profiles(
            "SELECT id, name FROM main.profiles WHERE id NOT IN (SELECT id FROM now.profiles NOT INDEXED) ORDER BY id",
        )?;
        kept.gone = self.profiles(
            "SELECT id, name FROM now.profiles NOT INDEXED WHERE id NOT IN (SELECT id FROM main.profiles) ORDER BY id",
        )?;
        let mut statement = self.db.prepare(&format!(
            "SELECT p.id, p.name, n.name FROM main.profiles AS p JOIN now.profiles AS n NOT INDEXED ON n.id = p.id \
             WHERE p.id NOT IN (SELECT id FROM {KEPT}) ORDER BY p.id"
        ))?;
        let mut found = statement.query([])?;
        while let Some(row) = found.next()? {
            let id = row.get(0)?;
            kept.other
                .push((profile(id, row.get_ref(1)?), profile(id, row.get_ref(2)?)));
        }
        Ok(())
    }

    /// The receiver's slots that today's database gives the profiles of `others`, and none of the rest reads
    /// (`backup._other_slots`)
    fn other_slots(&self, others: &[(Profile, Profile)]) -> Result<Vec<String>, StoreError> {
        if others.is_empty() {
            return Ok(Vec::new());
        }
        let mut statement = self
            .db
            .prepare("SELECT id, watch_file FROM now.profiles NOT INDEXED ORDER BY id")?;
        let profiles: Vec<(i64, Option<String>)> = statement
            .query_map([], |row| Ok((row.get(0)?, row.get(1).ok())))?
            .collect::<Result<_, _>>()?;
        // the first that reads the receiver's own summary has its slot, which has no number
        let first = profiles
            .iter()
            .find(|(_, file)| slot_read(file.as_deref()).as_deref() == Some(""))
            .map(|(id, _)| *id);
        let secrets = secret_slots(self.db, self.ready.ring, NOW)?;
        let held = |of: i64| match secrets.get(&of).and_then(Option::as_ref) {
            Some(slot) => slot.clone(),
            None if first == Some(of) => String::new(),
            None => of.to_string(),
        };
        let ids: BTreeSet<i64> = others.iter().map(|(was, _)| was.id).collect();
        let mut theirs: BTreeSet<String> = ids.iter().map(|id| held(*id)).collect();
        for (id, file) in profiles.iter().filter(|(id, _)| !ids.contains(id)) {
            theirs.remove(&held(*id));
            if let Some(slot) = slot_read(file.as_deref()) {
                theirs.remove(&slot);
            }
        }
        let mut slots: Vec<String> = theirs.into_iter().collect();
        slots.sort_by_key(|slot| (!slot.is_empty(), slot.parse::<u64>().unwrap_or_default()));
        Ok(slots)
    }
}

/// Whether every yes or no of the rows that stay is one: a session's is not asked, as everybody is signed out
pub(crate) fn flags_fit(db: &Connection) -> Result<bool, StoreError> {
    for (table, column) in flag_columns() {
        if table == "sessions" {
            continue;
        }
        let (table, column) = (quoted(table), quoted(column));
        let sql = format!(
            "SELECT EXISTS(SELECT 1 FROM main.{table} NOT INDEXED WHERE typeof({column}) <> 'integer' \
             OR {column} NOT IN (0, 1))"
        );
        if db.query_row(&sql, [], |row| row.get(0))? {
            return Ok(false);
        }
    }
    Ok(true)
}

fn profile(id: i64, name: ValueRef<'_>) -> Profile {
    let name = match name {
        ValueRef::Text(text) => String::from_utf8_lossy(text).into_owned(),
        _ => String::new(),
    };
    Profile {
        id,
        name: Shown::new(&name),
    }
}

/// What a sealed setting holds, an object; none where it can't be read. Nothing there is an empty one
fn said(ring: &Keyring, stored: ValueRef<'_>) -> Option<Value> {
    let stored = match stored {
        ValueRef::Null => "",
        value => value.as_str().ok()?,
    };
    if stored.is_empty() {
        return gate::parse("{}");
    }
    let text = open_text(SETTING, ring, stored).ok()?;
    gate::parse(&text).filter(|value| matches!(value, Value::Object(_)))
}

const SETTING: crate::sealed::Place = crate::sealed::Place {
    table: "settings",
    column: "sealed",
};

fn value_of<'v>(object: &'v Value, key: &str) -> Option<&'v Value> {
    match object {
        Value::Object(object) => object.get(key),
        _ => None,
    }
}

/// As Python takes a value for yes
fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(yes)) => *yes,
        Some(Value::Str(text)) => !text.as_str().is_empty(),
        Some(Value::Array(all)) => !all.is_empty(),
        Some(Value::Object(all)) => all.iter().next().is_some(),
        Some(number) => number_of(number) != Some(0.0),
    }
}

fn number_of(value: &Value) -> Option<f64> {
    let style = pycompat::json::Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    match value {
        Value::Bool(yes) => Some(f64::from(u8::from(*yes))),
        Value::Str(_) | Value::Null | Value::Array(_) | Value::Object(_) => None,
        number => pycompat::json::write(number, style).parse().ok(),
    }
}

/// Whether today's setting keeps the cycle records the backup's was of: on, and no deletion asked for since
fn keeps(was: Option<&Value>, is: &Value) -> bool {
    let asked = |of: Option<&Value>| {
        of.and_then(|of| value_of(of, "purge"))
            .filter(|purge| !matches!(purge, Value::Null))
            .cloned()
    };
    truthy(value_of(is, "on")) && asked(Some(is)).is_none_or(|purge| asked(was) == Some(purge))
}

/// The slot a profile's summary file says it reads: a number's, or the receiver's own, which has none. The file of
/// imported watch data that the app sets for a profile (`watch_store.own_path`) reads no slot
fn slot_read(file: Option<&str>) -> Option<String> {
    let file = file.filter(|file| !file.is_empty())?;
    let file = manifest::plain(file);
    let file = file.to_str()?;
    // the name of the folder of `profiles` that the file is in, with `below` under that folder
    let folder = |below: &str| {
        file.strip_suffix(below)
            .and_then(|folder| folder.rsplit_once('/'))
            .filter(|(above, _)| above.ends_with("/profiles"))
            .map(|(_, name)| name)
    };
    let number = |name: &str| !name.is_empty() && name.bytes().all(|byte| byte.is_ascii_digit());
    if folder("/watch/daily.json").is_some_and(number) {
        return None;
    }
    Some(folder("/daily.json").unwrap_or("").to_owned())
}

/// The slot in a phone's secret, where it has a secret and a slot as the app writes one
fn secrets_slot(held: &Value) -> Option<String> {
    if !truthy(value_of(held, "secret")) {
        return None;
    }
    match value_of(held, "slot") {
        Some(Value::Str(slot)) => Some(slot.as_str().to_owned()).filter(|slot| is_slot(slot)),
        _ => None,
    }
}

/// Whether SQLite finds the database attached as `now` sound
fn sound(db: &Connection) -> Result<bool, StoreError> {
    let said: String = db.query_row("PRAGMA now.quick_check(1)", [], |row| row.get(0))?;
    Ok(said == "ok")
}

/// Whether it is the database that SQLite can make nothing of, rather than the disk or another's lock
pub(crate) fn unmade(error: &StoreError) -> bool {
    match error {
        StoreError::Damaged | StoreError::Constraint => true,
        StoreError::Sql { code } => code & 0xff == ffi::SQLITE_ERROR,
        _ => false,
    }
}

/// What today's database at `copy`, a copy of it, is to the backup's, which is open as `db`: attached as `now` where
/// it is this install's
fn judged(db: &Connection, ring: &Keyring, copy: &Path) -> Result<Today, StoreError> {
    let asked = (|| -> Result<BTreeSet<String>, StoreError> {
        let path = copy
            .to_str()
            .ok_or(StoreError::Io(std::io::ErrorKind::InvalidInput))?;
        db.execute("ATTACH DATABASE ?1 AS now", [path])?;
        open::own_cache(db, NOW)?;
        if !sound(db)? {
            // an index can be wrong where every table is whole, and the copy is ours to mend
            for table in tables(db, NOW)? {
                db.execute_batch(&format!("REINDEX now.{}", quoted(&table)))?;
            }
            if !sound(db)? {
                return Ok(BTreeSet::new());
            }
        }
        tables(db, NOW)
    })();
    let found = match asked {
        Ok(found) => found,
        Err(error) if unmade(&error) => BTreeSet::new(),
        Err(error) => return Err(error),
    };
    if found.is_empty() {
        return Ok(Today::Unreadable);
    }
    if !found.contains("users") || !found.contains("meta") {
        return Ok(Today::AnotherInstall);
    }
    let pepper = |schema: &str| -> Result<Option<Result<String, ()>>, StoreError> {
        let stored = db
            .query_row(
                &format!("SELECT v FROM {schema}.meta NOT INDEXED WHERE k = 'pepper'"),
                [],
                |row| row.get::<_, Cell>(0),
            )
            .optional()?;
        Ok(match stored {
            None | Some(Cell::Null) => None,
            Some(Cell::Text(text)) if text.is_empty() => None,
            Some(Cell::Text(text)) => Some(
                opened_mark(ring, &text)
                    .map(|opened| opened.to_string())
                    .map_err(drop),
            ),
            Some(_) => Some(Err(())),
        })
    };
    let ours = pepper("main")?;
    let theirs = match pepper(NOW) {
        // the row itself can't be read
        Err(StoreError::Damaged) => return Ok(Today::Unreadable),
        theirs => theirs?,
    };
    if matches!(ours, Some(Err(()))) || theirs != ours {
        return Ok(Today::AnotherInstall);
    }
    Ok(Today::Settled)
}

fn tables(db: &Connection, schema: &str) -> Result<BTreeSet<String>, StoreError> {
    let sql = format!("SELECT name FROM {schema}.sqlite_master WHERE type = 'table'");
    let mut statement = db.prepare(&sql)?;
    let found = statement.query_map([], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// The slot each profile's phone secret names in the database `schema`, by the first such setting it has: read once, as
/// there may be many profiles
fn secret_slots(
    db: &Connection,
    ring: &Keyring,
    schema: &str,
) -> Result<BTreeMap<i64, Option<String>>, StoreError> {
    let sql = format!(
        "SELECT profile_id, sealed FROM {schema}.settings NOT INDEXED WHERE key = '_watch.receiver' \
         AND user_id IS NULL"
    );
    let mut statement = db.prepare(&sql)?;
    let mut found = statement.query([])?;
    let mut slots = BTreeMap::new();
    while let Some(row) = found.next()? {
        if let ValueRef::Integer(profile) = row.get_ref(0)? {
            let stored = row.get_ref(1)?;
            slots
                .entry(profile)
                .or_insert_with(|| said(ring, stored).as_ref().and_then(secrets_slot));
        }
    }
    Ok(slots)
}

/// The longest watch file that is looked up: the system opens none longer
const MOST_PATH: usize = 4096;

/// A path without its `.` and `..`, and, where its start is there, also as the links of that lead to it
fn spellings(path: &str) -> Vec<PathBuf> {
    let mut found = vec![manifest::plain(path)];
    if path.len() > MOST_PATH {
        return found;
    }
    let followed = Path::new(path).ancestors().find_map(|start| {
        let real = fs::canonicalize(start).ok()?; // weakened: one that leads nowhere is only what is written
        let on = Path::new(path).strip_prefix(start).ok()?; // weakened: a start of the path is one
        real.join(on).to_str().map(manifest::plain)
    });
    found.extend(followed);
    found
}

/// The watch files today's profiles have, and the folders they are directly in, each by its [`spellings`]
#[derive(Default)]
struct Watched {
    files: BTreeSet<PathBuf>,
    folders: BTreeSet<PathBuf>,
    /// The files of the profiles that are the same in the backup, by number
    own: BTreeMap<i64, Vec<PathBuf>>,
}

impl Watched {
    fn today(db: &Connection) -> Result<Self, StoreError> {
        let mut watched = Self::default();
        if !columns(db, NOW, "profiles")?
            .iter()
            .any(|column| column == "watch_file")
        {
            return Ok(watched);
        }
        let mut statement = db.prepare(&format!(
            "SELECT id, watch_file, id IN (SELECT id FROM {KEPT}) FROM now.profiles NOT INDEXED"
        ))?;
        let mut found = statement.query([])?;
        while let Some(row) = found.next()? {
            let Ok(path) = row.get_ref(1)?.as_str() else {
                continue;
            };
            if path.is_empty() {
                continue;
            }
            let spelled = spellings(path);
            let folders = spelled.iter().filter_map(|one| one.parent());
            watched.folders.extend(folders.map(Path::to_path_buf));
            watched.files.extend(spelled.iter().cloned());
            if row.get(2)? {
                watched.own.insert(row.get(0)?, spelled);
            }
        }
        Ok(watched)
    }

    /// Whether the path leads to what is another of today's profiles': its watch file, where this one hasn't that file,
    /// or what is in the folder of it, where this one has no file directly in that folder.
    ///
    /// The folder of a file is the one it is directly in, none above that one. In it are the folder itself and all below
    /// it, but for a `profiles/<number>` further down whose number is this profile's or its secret's, which is a slot's
    /// own folder; the root, or no folder at all, has only what is directly in it, or every path would be in it. A
    /// folder that this profile has a file directly in, and what is directly in that, is this profile's
    fn anothers(&self, profile: i64, slot: Option<&str>, path: &str) -> bool {
        let own = self
            .own
            .get(&profile)
            .map(Vec::as_slice)
            .unwrap_or_default();
        let has = |file: &Path| own.iter().any(|one| one == file);
        let has_in = |folder: &Path| own.iter().any(|one| one.parent() == Some(folder));
        let number = profile.to_string();
        let own_slot = |below: &Path| {
            let parts: Vec<&OsStr> = below.components().map(|part| part.as_os_str()).collect();
            parts.windows(2).any(|pair| {
                matches!(pair, [above, name] if *above == "profiles"
                    && name.to_str().is_some_and(|name| name == number || Some(name) == slot))
            })
        };
        let spelled = spellings(path);
        let file = !spelled.iter().any(|one| has(one))
            && spelled.iter().any(|one| self.files.contains(one));
        file || spelled.iter().any(|one| {
            if has_in(one) || one.parent().is_some_and(has_in) {
                return false;
            }
            one.ancestors().enumerate().any(|(up, folder)| {
                self.folders.contains(folder)
                    && !has_in(folder)
                    && (up < 2
                        || folder.parent().is_some()
                            && !one.strip_prefix(folder).is_ok_and(own_slot))
            })
        })
    }
}

/// Takes out of the restored rows a watch file that leads to what is another profile's, and says of which profiles:
/// whoever reads the file serves what its path says. One that today's database, where it is `ours`, has for the same
/// person is let be
fn others_watch_files(
    ready: &Ready<'_>,
    secrets: &BTreeMap<i64, Option<String>>,
    ours: bool,
) -> Result<Vec<i64>, StoreError> {
    let db = ready.db;
    let today = match ours {
        true => Watched::today(db)?,
        false => Watched::default(),
    };
    let mut removed = Vec::new();
    let mut statement = db.prepare(
        "SELECT id, watch_file FROM main.profiles NOT INDEXED WHERE watch_file IS NOT NULL ORDER BY id",
    )?;
    let mut found = statement.query([])?;
    while let Some(row) = found.next()? {
        let id: i64 = row.get(0)?;
        let slot = secrets.get(&id).and_then(Option::as_deref);
        let path = row.get_ref(1)?.as_str();
        // taken out whoever's it is: it is no file that can be opened
        let long = path.as_ref().is_ok_and(|path| path.len() > MOST_PATH);
        let anothers = match path {
            Ok(path) if !long => {
                anothers_file(path, id, slot, &ready.data) || today.anothers(id, slot, path)
            }
            _ => true,
        };
        if long || anothers && !(ours && todays_own(db, id)?) {
            removed.push(id);
        }
    }
    drop(found);
    for id in &removed {
        db.execute(
            "UPDATE main.profiles SET watch_file = NULL WHERE id = ?1",
            [id],
        )?;
    }
    Ok(removed)
}

/// Whether today's database has the restored profile's watch file, the same path for the same person
fn todays_own(db: &Connection, profile: i64) -> Result<bool, StoreError> {
    let theirs = columns(db, NOW, "profiles")?;
    if !theirs.iter().any(|column| column == "watch_file") {
        return Ok(false);
    }
    Ok(db.query_row(
        "SELECT EXISTS(SELECT 1 FROM main.profiles AS p NOT INDEXED JOIN now.profiles AS n NOT INDEXED ON n.id = p.id \
         WHERE p.id = ?1 AND p.id IN (SELECT id FROM temp.kept_profiles) \
         AND n.watch_file = p.watch_file COLLATE BINARY)",
        [profile],
        |row| row.get(0),
    )?)
}

/// The slots a database's meta row asks the receiver to delete, each with its token; none where it can't be read
fn asked(db: &Connection, schema: &str) -> Result<Object, StoreError> {
    let sql = format!("SELECT v FROM {schema}.meta NOT INDEXED WHERE k = ?1");
    let stored = db
        .query_row(&sql, [DELETED], |row| row.get::<_, Cell>(0))
        .optional()?;
    let slots = match stored {
        // refused, not passed over: what isn't read asks for nothing
        Some(Cell::Text(text)) if !read::parsable(&text, Limits::server().values) => {
            return Err(StoreError::Body {
                table: "meta",
                column: "v",
            });
        }
        Some(Cell::Text(text)) => gate::parse(&text),
        _ => None,
    };
    Ok(match slots {
        Some(Value::Object(slots)) => slots,
        _ => Object::new(),
    })
}

/// Every slot that a profile of today's has: its number, the one its phone secret names and the one its watch file reads
fn slots_of_today(db: &Connection, ring: &Keyring) -> Result<BTreeSet<String>, StoreError> {
    let mut slots = BTreeSet::new();
    let theirs = columns(db, NOW, "profiles")?;
    if !theirs.is_empty() {
        let file = match theirs.iter().any(|column| column == "watch_file") {
            true => "watch_file",
            false => "NULL",
        };
        let mut statement =
            db.prepare(&format!("SELECT id, {file} FROM now.profiles NOT INDEXED"))?;
        let mut found = statement.query([])?;
        while let Some(row) = found.next()? {
            let file: Option<String> = row.get(1).ok(); // weakened: what is no text names no slot
            slots.insert(row.get::<_, i64>(0)?.to_string());
            slots.extend(slot_read(file.as_deref()));
        }
    }
    if !columns(db, NOW, "settings")?.is_empty() {
        slots.extend(secret_slots(db, ring, NOW)?.into_values().flatten());
    }
    Ok(slots)
}

/// The slots the receiver is asked to delete after the restore: those the backup asks for, and today's where its
/// database is `ours`, but for every slot that a restored profile reads, by its number, its phone secret or its watch
/// file. The backup's are taken for the receiver's own slot and for numbers of those a backup may bring, and not for a
/// slot that a profile of today's has in any of those three ways. Rust's own rules: 0.4.2 takes the backup's
fn slots_to_delete(
    ready: &Ready<'_>,
    secrets: &BTreeMap<i64, Option<String>>,
    ours: bool,
) -> Result<(), RestoreError> {
    let db = ready.db;
    let backups = asked(db, "main")?;
    let mut todays = Object::new();
    let mut todays_slots = BTreeSet::new();
    if ours {
        todays = asked(db, NOW)?;
        todays_slots = slots_of_today(db, ready.ring)?;
    }
    let theirs = backups.iter().filter(|(slot, _)| {
        let slot = slot.as_str();
        let number = slot.bytes().all(|byte| byte.is_ascii_digit())
            && slot
                .parse::<i64>()
                .is_ok_and(|number| number <= schema::MOST_BROUGHT);
        (slot.is_empty() || number) && !todays_slots.contains(slot)
    });
    let mut read = BTreeSet::new();
    let mut statement = db
        .prepare("SELECT id, watch_file FROM main.profiles NOT INDEXED")
        .map_err(StoreError::from)?;
    let mut found = statement.query([]).map_err(StoreError::from)?;
    while let Some(row) = found.next().map_err(StoreError::from)? {
        let id: i64 = row.get(0).map_err(StoreError::from)?;
        let file: Option<String> = row.get(1).ok(); // weakened: what is no text names no slot
        read.insert(id.to_string());
        read.extend(secrets.get(&id).cloned().flatten());
        read.extend(slot_read(file.as_deref()));
    }
    let mut slots = Object::new();
    for (slot, token) in theirs.chain(todays.iter()) {
        if !read.contains(slot.as_str()) {
            slots.insert(slot.clone(), token.clone());
        }
    }
    let same = slots.iter().count() == backups.iter().count()
        && slots
            .iter()
            .all(|(slot, token)| backups.get(slot.as_str()) == Some(token));
    if same {
        return Ok(());
    }
    db.execute("DELETE FROM main.meta WHERE k = ?1", [DELETED])
        .map_err(|error| refused(error.into()))?;
    if slots.iter().next().is_some() {
        let style = pycompat::json::Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        };
        db.execute(
            "INSERT INTO main.meta(k, v) VALUES(?1, ?2)",
            [
                DELETED,
                &pycompat::json::write(&Value::Object(slots), style),
            ],
        )
        .map_err(|error| refused(error.into()))?;
    }
    Ok(())
}

/// Whether the path goes by a `profiles/<number>` that is neither this profile's number nor the one its secret names,
/// or is in another profile's folder of the data folder. A path in the data folder is judged by what is below that.
/// Any other path is the install's to set
fn anothers_file(path: &str, profile: i64, slot: Option<&str>, data: &[PathBuf]) -> bool {
    let plain = manifest::plain(path);
    let own = profile.to_string();
    let is = |part: &OsStr, name: &str| part.eq_ignore_ascii_case(name);
    let another = |number: &OsStr| {
        number.to_str().is_some_and(|number| {
            number.bytes().all(|byte| byte.is_ascii_digit())
                && number != own
                && Some(number) != slot
        })
    };
    // the data folder's own path may go by a number, which is no profile's of this path
    let within = data.iter().find(|data| plain.starts_with(data));
    // as it is written, and without its `..`: a folder that a `..` leaves is gone through all the same
    let numbered = [Path::new(path), plain.as_path()].iter().any(|path| {
        let below = within.and_then(|data| path.strip_prefix(data).ok()); // weakened: else the whole of it is judged
        let path = below.unwrap_or(path);
        let parts: Vec<&OsStr> = path.components().map(|part| part.as_os_str()).collect();
        parts
            .windows(2)
            .any(|pair| matches!(pair, [above, number] if is(above, "profiles") && another(number)))
    });
    numbered
        || data.iter().any(|data| {
            let Ok(below) = plain.strip_prefix(data) else {
                return false;
            };
            let mut below = below.components().map(|part| part.as_os_str());
            below.next().is_some_and(|top| is(top, "profiles"))
                && below.next().is_some_and(|of| of != own.as_str())
        })
}

/// Attaches the copy of today's database, if there is one, and says what it is
pub(crate) fn today(ready: &Ready<'_>, copy: Option<PathBuf>) -> Result<Today, StoreError> {
    match copy {
        None => Ok(Today::None),
        Some(copy) => judged(ready.db, ready.ring, &copy),
    }
}

/// Makes the backup's database the one to restore: today's access kept where today's database is this install's, else
/// the backup's as it is, with the settings it brings named; everybody is signed out either way (`backup._ready`).
/// Going back from an update, the backup's is as it is also over this install's, and today's activity comes along
pub(crate) fn keep_access(
    ready: &mut Ready<'_>,
    today: Today,
    going_back: bool,
) -> Result<Kept, RestoreError> {
    let db = ready.db;
    let mut kept = Kept {
        left_out: Some(0),
        ..Kept::default()
    };
    // one that the backup has already is let be
    db.execute_batch(
        "CREATE TABLE temp.broken AS SELECT * FROM pragma_foreign_key_check(NULL, 'main')",
    )
    .map_err(StoreError::from)?;
    // in a transaction of its own, while the journal is on the disk: in memory, it would hold all that goes
    let sessions = db
        .execute("DELETE FROM main.sessions", [])
        .map_err(|error| refused(error.into()))?;
    kept.sessions = sessions as u64;
    // a statement that fails has to be undone whole, where the rest goes on
    if going_back {
        db.pragma_update(None, "journal_mode", "MEMORY")
            .map_err(StoreError::from)?;
    }
    db.execute_batch("BEGIN").map_err(StoreError::from)?;
    let ours = matches!(today, Today::Settled);
    match today.why(going_back) {
        None => {
            merged(ready, &mut kept)?;
            kept.kept = true;
        }
        why => {
            if going_back {
                carried(ready, &mut kept)?;
            }
            kept.why = why;
            // what such a database has of activity can't be counted as this install's
            if matches!(why, Some(Why::Unreadable | Why::AnotherInstall)) {
                kept.left_out = None;
            }
            as_it_is(db, &mut kept)?;
        }
    }
    let secrets = secret_slots(db, ready.ring, "main")?;
    kept.watch_removed = others_watch_files(ready, &secrets, ours)?;
    slots_to_delete(ready, &secrets, ours)?;
    db.execute_batch("COMMIT")
        .map_err(|error| refused(error.into()))?;
    // the copy is let go of, whatever it was taken for
    let attached: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM pragma_database_list WHERE name = 'now')",
            [],
            |row| row.get(0),
        )
        .map_err(StoreError::from)?;
    if attached {
        db.execute_batch("DETACH DATABASE now")
            .map_err(StoreError::from)?;
    }
    let broken: bool = db
        .query_row(
            "SELECT EXISTS(SELECT * FROM pragma_foreign_key_check(NULL, 'main') EXCEPT SELECT * FROM temp.broken)",
            [],
            |row| row.get(0),
        )
        .map_err(StoreError::from)?;
    if broken {
        return Err(RestoreError::TodaysRows);
    }
    Ok(kept)
}

/// Today's activity since the backup's last entry into the backup's database (`backup._carry_activity`): a profile's
/// only where the number is the same profile's, and naming an account only where the number is the same account's.
/// Going back is refused for none of these lines: one that can't be brought along is left out, and counted. Where none
/// can be, as the step can't be asked of today's tables, none comes and they aren't counted
fn carried(ready: &Ready<'_>, kept: &mut Kept) -> Result<(), RestoreError> {
    let db = ready.db;
    let both = Both {
        ready,
        db,
        now: tables(db, NOW)?,
    };
    let last: i64 = db
        .query_row("SELECT IFNULL(MAX(id), 0) FROM main.activity", [], |row| {
            row.get(0)
        })
        .map_err(StoreError::from)?;
    kept.left_out = match both.lines(last, kept) {
        Ok(()) => both.left_out()?,
        // as another version's tables make them fail
        Err(error) if left_behind(&error) => None,
        Err(error) => return Err(error.into()),
    };
    Ok(())
}

/// Whether a line of today's that failed with this is left out, rather than the way back stopped
fn left_behind(error: &StoreError) -> bool {
    match error {
        StoreError::Sql { code } if code & 0xff == ffi::SQLITE_TOOBIG => true,
        error => unmade(error),
    }
}

/// Today's access into the backup's database, table by table (`backup._keep_access`)
fn merged(ready: &Ready<'_>, kept: &mut Kept) -> Result<(), RestoreError> {
    let db = ready.db;
    let both = Both {
        ready,
        db,
        now: tables(db, NOW)?,
    };
    both.merge("users", "username").map_err(refused)?;
    both.same_profiles().map_err(refused)?;
    both.sources().map_err(refused)?;
    kept.cycle = both.cycle_gone().map_err(refused)?;
    both.note_cycle(&kept.cycle)?;
    both.access().map_err(refused)?;
    both.settings().map_err(refused)?;
    both.meta().map_err(refused)?;
    for table in OFFSITE_TABLES {
        both.run(&format!("DELETE FROM main.{}", quoted(table)))
            .map_err(refused)?;
        if both.now.contains(*table) {
            both.copy(table, "", &[]).map_err(refused)?;
        }
    }
    both.activity().map_err(refused)?;
    kept.left_out = both.left_out().map_err(refused)?;
    if both.now.contains("update_runs") {
        both.run("DELETE FROM main.update_runs").map_err(refused)?;
        both.history("update_runs", "created_by", "")
            .map_err(refused)?;
    }
    both.counts().map_err(refused)?;
    both.told(kept).map_err(refused)?;
    kept.slots = both.other_slots(&kept.other).map_err(refused)?;
    let mut statement = db
        .prepare("SELECT profile_id, id FROM main.connections WHERE state = 'disconnected'")
        .map_err(StoreError::from)?;
    kept.stores = statement
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))
        .and_then(Iterator::collect)
        .map_err(|error| refused(error.into()))?;
    match flags_fit(db)? {
        true => Ok(()),
        false => Err(RestoreError::TodaysRows),
    }
}

/// The backup's database where nothing of today's is kept: its install settings named, and this install another one to
/// where off-site copies are sent
fn as_it_is(db: &Connection, kept: &mut Kept) -> Result<(), RestoreError> {
    if !flags_fit(db)? {
        return Err(Problem::Flags.into());
    }
    kept.taken = taken(db)?;
    let delete = |key: &str| -> Result<usize, StoreError> {
        Ok(db.execute("DELETE FROM main.meta WHERE k = ?1", params![key])?)
    };
    delete("offsite.uid")?;
    kept.offsite_phrase = delete("offsite.recovery")? > 0;
    Ok(())
}

/// The install's settings the database has saved (`backup._install_settings`)
fn taken(db: &Connection) -> Result<Taken, StoreError> {
    let mut statement = db.prepare(&format!(
        "SELECT key FROM main.settings WHERE {INSTALL_ROWS} ORDER BY id"
    ))?;
    let settings = statement
        .query_map([], |row| row.get::<_, String>(0))?
        .map(|key| key.map(|key| Shown::new(&key)))
        .collect::<Result<_, _>>()?;
    // by key, what is saved of the install's: the text where it is one
    let mut saved = Vec::new();
    for key in INSTALL_META {
        let value = db
            .query_row("SELECT v FROM main.meta WHERE k = ?1", [key], |row| {
                row.get::<_, Cell>(0)
            })
            .optional()?;
        if let Some(value) = value {
            saved.push((*key, value));
        }
    }
    let text = |key: &str| match saved.iter().find(|(of, _)| *of == key) {
        Some((_, Cell::Text(text))) => Some(text.as_str()),
        _ => None,
    };
    let there = |key: &str| text(key).is_some_and(|text| !text.is_empty());
    let own = saved
        .iter()
        .any(|(key, _)| !key.starts_with("outside.proxy_password") && !key.starts_with("offsite."));
    let backup_schedule = own.then(|| {
        let schedule = SCHEDULES
            .into_iter()
            .find(|schedule| text("backup.schedule") == Some(*schedule));
        let keep = text("backup.keep").and_then(|keep| keep.parse().ok());
        (schedule.unwrap_or("off"), keep.unwrap_or(KEEP_DEFAULT))
    });
    Ok(Taken {
        settings,
        proxy_password: there("outside.proxy_password"),
        offsite_signin: there("offsite.secret"),
        offsite_keys: there("offsite.keys"),
        offsite_host_key: there("offsite.hostkey"),
        backup_schedule,
    })
}

#[cfg(test)]
#[path = "../../tests/unit/restore_access.rs"]
mod tests;
