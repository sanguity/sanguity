//! Who did what, as the activity log keeps it (`server/activity.py`). These are the log's only doors: [`log`],
//! [`once`], [`prune`], [`for_profile`], [`for_accounts`], [`older_than`], [`latest`], [`outside_lines`],
//! [`clear_outside`] and [`codes_stopped`]. No line is changed, and none is removed but by age, or as an admin clears
//! those of contacts with other computers, which is a line of its own.
//!
//! **Who may ask is the caller's**: a profile's log is for its owners, the accounts' for admins. Here a reader is held
//! to one thing alone: the line about a private item is its writer's ([`PRIVATE`]).
//!
//! A line holds what a person did. Nothing here has a `Debug` that shows it.

use std::fmt;

use pycompat::json::{Int, Object, Value};
use rusqlite::types::Value as Given;
use rusqlite::{OptionalExtension, params, params_from_iter};

use crate::error::StoreError;
use crate::rows::install::job_queue::Unsound;
use crate::rows::runs::contacts;
use crate::rows::{ProfileId, UserId, activity as table, past_damage};
use crate::sealed::KeptAscii;
use crate::tx::{Read, Write};

/// The `item` of a line about a visit prep item that only its writer sees: theirs alone to read
pub const PRIVATE: &str = "private";

/// One day, in seconds: how often old lines are removed
const DAY: i64 = 86_400;

/// The mark of the last clean-up, in `meta`
const MARK: &str = "activity_pruned";

macro_rules! actions {
    (
        profile { $($own:ident = $text:literal,)+ }
        account { $({ $($more:ident = $said:literal,)* } $($shared:ident)?)+ }
    ) => {
        /// What was done
        #[derive(Clone, PartialEq, Eq)]
        pub enum Action {
            $($own,)+
            $($($more,)*)+
            /// A name a line holds that is none of the above: read, never written
            Other(String),
        }

        impl Action {
            /// What a profile's log holds (`PROFILE_ACTIONS`)
            pub const PROFILE: &[Self] = &[$(Self::$own,)+];

            /// What the accounts' log holds (`ACCOUNT_ACTIONS`): `{..} Name` names one of a profile's too
            pub const ACCOUNT: &[Self] = &[$($(Self::$more,)* $(Self::$shared,)?)+];

            /// As the column holds it
            pub fn as_str(&self) -> &str {
                match self {
                    $(Self::$own => $text,)+
                    $($(Self::$more => $said,)*)+
                    Self::Other(name) => name,
                }
            }

            /// The action of that name
            pub fn named(name: &str) -> Self {
                match name {
                    $($text => Self::$own,)+
                    $($($said => Self::$more,)*)+
                    other => Self::Other(other.to_owned()),
                }
            }
        }
    };
}

actions! {
    profile {
        View = "view",
        Document = "document",
        Create = "create",
        Rename = "rename",
        Share = "share",
        Unshare = "unshare",
        Import = "import",
        Reload = "reload",
        Export = "export",
        Upload = "upload",
        Discard = "discard",
        Undo = "undo",
        Edit = "edit",
        Outside = "outside",
        Settings = "settings",
        Connect = "connect",
        Disconnect = "disconnect",
        Calendar = "calendar",
        Journal = "journal",
        Summary = "summary",
        Emergency = "emergency",
        WatchSecret = "watch.secret",
        Source = "source",
        Link = "link",
        Medication = "medication",
        Labmap = "labmap",
        Family = "family",
        Notify = "notify",
        Insurance = "insurance",
        Followup = "followup",
        Request = "request",
        OutsideCleared = "outside.cleared",
        Documents = "documents",
        Prep = "prep",
    }
    account {
        {
            Setup = "setup",
            Password = "password",
            AccountCreate = "account.create",
            AccountDisable = "account.disable",
            AccountEnable = "account.enable",
            AccountAdmin = "account.admin",
            AccountUnadmin = "account.unadmin",
            AccountReset = "account.reset",
            SecondStepOn = "2fa.on",
            SecondStepOff = "2fa.off",
            SecondStepCodes = "2fa.codes",
            SecondStepRecovery = "2fa.recovery",
            SecondStepReset = "2fa.reset",
            SecondStepStopped = "2fa.stopped",
            Require2fa = "settings.require_2fa",
            ProfileDelete = "profile.delete",
            AccountRemove = "account.remove",
            ProfileRepair = "profile.repair",
            LabmapChange = "labmap.change",
            LabmapRemove = "labmap.remove",
            LabmapUndo = "labmap.undo",
            SettingsUser = "settings.user",
            SettingsInstall = "settings.install",
            ConnectSource = "connect.source",
        } Outside {
            BackupCreate = "backup.create",
            BackupCheck = "backup.check",
            BackupFail = "backup.fail",
            BackupSchedule = "backup.schedule",
            BackupRestore = "backup.restore",
            BackupReplaced = "backup.replaced",
            OffsiteUpload = "offsite.upload",
            OffsiteCheck = "offsite.check",
            OffsiteFetch = "offsite.fetch",
            OffsitePrune = "offsite.prune",
            OffsiteFail = "offsite.fail",
            OffsiteMissing = "offsite.missing",
            OffsiteTest = "offsite.test",
            OffsiteConfigure = "offsite.configure",
            OffsitePhrase = "offsite.phrase",
            OffsitePolicy = "offsite.policy",
            OffsiteDelete = "offsite.delete",
            OffsiteOff = "offsite.off",
            DirectoryUpdate = "directory.update",
            RecordsRekey = "records.rekey",
            RecordsCopies = "records.copies",
            ServerRestart = "server.restart",
            NotifyTest = "notify.test",
            NotifyFail = "notify.fail",
            NotifyToken = "notify.token",
            NotifyTopic = "notify.topic",
            OcrLanguage = "ocr.language",
        } OutsideCleared {
            Diagnostic = "diagnostic",
            UpdateRequest = "update.request",
            UpdateCancel = "update.cancel",
            UpdateDone = "update.done",
            UpdateRollback = "update.rollback",
            UpdateFail = "update.fail",
            UpdateStuck = "update.stuck",
        }
    }
}

/// An unknown name is not shown: it is what a row holds
impl fmt::Debug for Action {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Other(_) => f.write_str("Other"),
            known => f.write_str(known.as_str()),
        }
    }
}

/// A list of names: the enum, `ALL` of it in order, each one's text and the one of a text
macro_rules! named {
    ($(#[$about:meta])* $list:ident { $($variant:ident = $name:literal,)+ }) => {
        $(#[$about])*
        #[derive(Debug, Clone, Copy, PartialEq, Eq)]
        pub enum $list {
            $($variant,)+
        }

        impl $list {
            pub const ALL: &[Self] = &[$(Self::$variant,)+];

            pub const fn as_str(self) -> &'static str {
                match self {
                    $(Self::$variant => $name,)+
                }
            }

            /// None for a text that is none of them
            pub fn named(name: &str) -> Option<Self> {
                Self::ALL.iter().copied().find(|one| one.as_str() == name)
            }
        }
    };
}
pub(crate) use named;

named! {
    /// The log's filter by group, each profile action in exactly one (`FILTER_GROUPS`)
    Group {
        Records = "records",
        Imports = "imports",
        Medications = "medications",
        Settings = "settings",
        Sharing = "sharing",
    }
}

impl Group {
    /// The actions shown under it
    pub const fn actions(self) -> &'static [Action] {
        match self {
            Self::Records => &[
                Action::View,
                Action::Document,
                Action::Edit,
                Action::Journal,
                Action::Family,
                Action::Labmap,
                Action::Insurance,
                Action::Followup,
                Action::Request,
                Action::Prep,
            ],
            Self::Imports => &[
                Action::Import,
                Action::Reload,
                Action::Upload,
                Action::Discard,
                Action::Undo,
                Action::Source,
                Action::Export,
                Action::Summary,
                Action::Emergency,
                Action::Documents,
            ],
            Self::Medications => &[Action::Medication],
            Self::Settings => &[
                Action::Create,
                Action::Rename,
                Action::Settings,
                Action::Notify,
                Action::WatchSecret,
            ],
            Self::Sharing => &[
                Action::Share,
                Action::Unshare,
                Action::Link,
                Action::Calendar,
                Action::Outside,
                Action::OutsideCleared,
                Action::Connect,
                Action::Disconnect,
            ],
        }
    }
}

named! {
    /// Who acts when no account does, by the name the line keeps
    System {
        CommandLine = "command line",
        SetupBuild = "setup build",
        ScheduledSync = "scheduled sync",
        ShareLink = "share link",
        ScheduledBackup = "scheduled backup",
        TimeLimit = "time limit",
        AccessEnded = "access ended",
        WeeklyDirectory = "weekly directory update",
        StartUp = "start-up",
        Notifications = "notifications",
        Updater = "updater",
    }
}

/// Who did it
#[derive(Clone, Copy)]
pub enum Actor<'a> {
    /// An account, with the name it has now, which the line keeps
    Account {
        user: UserId,
        name: &'a str,
    },
    System(System),
    /// An account that has been removed since it asked for what is being done
    Removed,
}

/// The name a removed account's line keeps. It is none of [`System`]'s, so the line reads as an account's that was
/// removed
const REMOVED: &str = "removed account";

/// A line to be written
#[derive(Clone, Copy)]
pub struct Entry<'a> {
    pub at: i64,
    /// None: the accounts' log
    pub profile: Option<ProfileId>,
    pub action: &'a Action,
    pub actor: Actor<'a>,
    /// An object; an empty one is kept as none
    pub detail: Option<&'a KeptAscii>,
    pub ip: Option<&'a str>,
    pub session: Option<i64>,
    pub item: Option<&'a str>,
    /// The days of `activity.days` as saved now, for the clean-up that goes with a line: None where the saved value
    /// can't be read, and then nothing is removed
    pub keep_days: Option<u32>,
    /// The install is a demo, where nothing is logged
    pub demo: bool,
}

/// A signed-in session
#[derive(Clone, Copy)]
pub struct Session<'a> {
    pub sid: i64,
    pub user: UserId,
    pub name: &'a str,
}

/// A line written once for a session, a person, a profile, an action and a key
#[derive(Clone, Copy)]
pub struct Once<'a> {
    pub at: i64,
    pub profile: ProfileId,
    pub action: &'a Action,
    pub ip: Option<&'a str>,
    /// Tells documents apart; kept as the line's `item`
    pub key: Option<&'a str>,
    pub keep_days: Option<u32>,
    pub demo: bool,
}

/// What the clean-up of old lines did
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pruned {
    /// One ran less than a day ago
    NotDue,
    /// The days aren't known: nothing was removed, and the caller says so
    DaysUnknown,
    Done,
}

/// Which of a profile's lines
pub struct Filter {
    /// One account's
    pub actor: Option<UserId>,
    pub action: Option<Action>,
    /// With `action`, also those shown with it (`FILTER_ALSO`)
    pub also: bool,
    pub group: Option<Group>,
}

impl Default for Filter {
    fn default() -> Self {
        Self {
            actor: None,
            action: None,
            also: true,
            group: None,
        }
    }
}

/// A line as it is read
pub struct Line {
    pub id: i64,
    pub at: i64,
    pub profile: Option<ProfileId>,
    pub actor_id: Option<UserId>,
    pub actor: String,
    pub action: Action,
    /// Empty where the line has none
    pub detail: Object,
    pub ip: Option<String>,
    /// Not shown to anyone by 0.4.2, nor is `item`
    pub session: Option<i64>,
    pub item: Option<String>,
    /// The account was removed since
    pub actor_removed: bool,
}

impl fmt::Debug for Line {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Line")
    }
}

/// A line's number, which the next page is asked from, and the line, or the column of it that can't be read
#[derive(Debug)]
pub struct Listed {
    pub id: i64,
    pub line: Result<Line, StoreError>,
}

const UNWRITTEN: StoreError = StoreError::Body {
    table: "activity",
    column: "action",
};

const NO_OBJECT: StoreError = StoreError::Body {
    table: "activity",
    column: "detail",
};

/// The most lines of one page
const PAGE: i64 = 500;

/// The most outside contacts read at once
const OUTSIDE: i64 = 5000;

/// Writes a line, and removes the old ones if a day has passed since that was done. None: nothing was written, the
/// install being a demo
pub fn log(into: &Write<'_>, entry: &Entry<'_>) -> Result<Option<Pruned>, StoreError> {
    // nobody can read a demo's log, and it would hold what visitors did
    if entry.demo {
        return Ok(None);
    }
    if matches!(entry.action, Action::Other(_)) {
        return Err(UNWRITTEN);
    }
    // a private item is some profile's: with none, every admin would read its line
    if entry.profile.is_none() && entry.item == Some(PRIVATE) {
        return Err(StoreError::Body {
            table: "activity",
            column: "item",
        });
    }
    let detail = match entry.detail {
        Some(detail) => match &detail.0 {
            Value::Object(object) if object.is_empty() => None,
            Value::Object(_) => Some(detail),
            _ => return Err(NO_OBJECT),
        },
        None => None,
    };
    let (actor_id, actor) = match entry.actor {
        Actor::Account { user, name } => (Some(user.0), name),
        Actor::System(system) => (None, system.as_str()),
        Actor::Removed => (None, REMOVED),
    };
    let line = table::New {
        id: None,
        at: entry.at,
        actor_id,
        actor,
        action: entry.action.as_str(),
        detail,
        ip: entry.ip,
        session_id: entry.session,
        item: entry.item,
    };
    table::insert(into, entry.profile, &line)?;
    prune(into, entry.at, entry.keep_days).map(Some)
}

/// Whether [`once`] has its line already
pub fn logged(
    of: &Read<'_>,
    session: &Session<'_>,
    profile: ProfileId,
    action: &Action,
    key: Option<&str>,
) -> Result<bool, StoreError> {
    // the person as well as the session: a session's number can have been another's, given again
    Ok(of.db.query_row(
        "SELECT EXISTS(SELECT 1 FROM activity WHERE session_id = ?1 AND actor_id IS ?2 AND profile_id = ?3
             AND action = ?4 AND IFNULL(item, '') = ?5)",
        params![
            session.sid,
            session.user.0,
            profile.0,
            action.as_str(),
            key.unwrap_or_default()
        ],
        |row| row.get(0),
    )?)
}

/// [`log`], unless the session's person has that line already. `detail` is asked only where the line is written
pub fn once<E: From<StoreError>>(
    into: &Write<'_>,
    session: &Session<'_>,
    once: &Once<'_>,
    detail: impl FnOnce() -> Result<Option<KeptAscii>, E>,
) -> Result<Option<Pruned>, E> {
    if once.demo {
        return Ok(None);
    }
    if logged(into, session, once.profile, once.action, once.key)? {
        return Ok(None);
    }
    let detail = detail()?;
    let entry = Entry {
        at: once.at,
        profile: Some(once.profile),
        action: once.action,
        actor: Actor::Account {
            user: session.user,
            name: session.name,
        },
        detail: detail.as_ref(),
        ip: once.ip,
        session: Some(session.sid),
        item: once.key,
        keep_days: once.keep_days,
        demo: once.demo,
    };
    Ok(log(into, &entry)?)
}

/// When the last clean-up ran; 0 where the mark is no time
fn last_pruned(of: &Read<'_>) -> Result<i64, StoreError> {
    let mark = match of.meta(MARK) {
        Ok(mark) => mark,
        Err(StoreError::Body { .. }) => None,
        Err(error) => return Err(error),
    };
    Ok(mark
        .filter(|mark| mark.len() <= 15 && mark.bytes().all(|byte| byte.is_ascii_digit()))
        .and_then(|mark| mark.parse().ok())
        .unwrap_or(0))
}

/// The time a line must be from to be among the last `days` at `now`
fn kept_since(now: i64, days: u32) -> i64 {
    now.saturating_sub(i64::from(days).saturating_mul(DAY))
}

/// Removes the lines older than `days`, at most once a day. An index that lacks one of them stops neither this nor what
/// is logged with it
pub fn prune(into: &Write<'_>, now: i64, days: Option<u32>) -> Result<Pruned, StoreError> {
    if now.saturating_sub(last_pruned(into)?) < DAY {
        return Ok(Pruned::NotDue);
    }
    let pruned = match days {
        Some(days) => {
            let before = kept_since(now, days);
            let damaged = |error: &StoreError| matches!(error, StoreError::Damaged);
            past_damage(into, &["activity"], damaged, || {
                let old = "DELETE FROM activity WHERE at < ?1";
                Ok::<_, StoreError>(into.db()?.execute(old, [before])?)
            })?;
            Pruned::Done
        }
        None => Pruned::DaysUnknown,
    };
    into.meta_set(MARK, Some(&now.to_string()))?;
    Ok(pruned)
}

/// Line `id` of the profile, or of the accounts
fn line(of: &Read<'_>, profile: Option<ProfileId>, id: i64) -> Result<Option<Line>, StoreError> {
    let Some(row) = table::get(of, profile, id)? else {
        return Ok(None);
    };
    let mut detail = match &row.detail {
        // an empty text is no detail, as a NULL is
        Some(sealed) if sealed.stored() != Some("") => match of.open(sealed) {
            Ok(KeptAscii(Value::Object(object))) => object,
            _ => return Err(NO_OBJECT),
        },
        _ => Object::new(),
    };
    // lines from before the `item` column
    detail.remove("key");
    let system = System::ALL
        .iter()
        .any(|system| system.as_str() == row.actor);
    Ok(Some(Line {
        id,
        at: row.at,
        profile: row.profile_id.map(ProfileId),
        actor_removed: row.actor_id.is_none() && !system,
        actor_id: row.actor_id.map(UserId),
        actor: row.actor,
        action: Action::named(&row.action),
        detail,
        ip: row.ip,
        session: row.session_id,
        item: row.item,
    }))
}

/// The newest lines that `held` picks, its `?`s being `values`
fn page(
    of: &Read<'_>,
    profile: Option<ProfileId>,
    mut held: String,
    mut values: Vec<Given>,
    before: Option<i64>,
    limit: i64,
) -> Result<Vec<Listed>, StoreError> {
    if let Some(before) = before.filter(|&before| before != 0) {
        held.push_str(" AND id < ?");
        values.push(Given::Integer(before));
    }
    values.push(Given::Integer(limit.clamp(1, PAGE)));
    let sql = format!("SELECT id FROM activity WHERE {held} ORDER BY id DESC LIMIT ?");
    let mut statement = of.db.prepare(&sql)?;
    let ids = statement
        .query_map(params_from_iter(values), |row| row.get(0))?
        .collect::<Result<Vec<i64>, _>>()?;
    let listed = ids.into_iter().filter_map(|id| {
        let line = line(of, profile, id).transpose()?;
        Some(Listed { id, line })
    });
    Ok(listed.collect())
}

/// How many lines are older than `days` at `now`, which a clean-up that keeps that many days removes
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Older {
    /// Of the profiles' logs
    pub profiles: i64,
    /// Of the accounts' log
    pub install: i64,
}

/// (`settings._activity_goes`)
pub fn older_than(of: &Read<'_>, now: i64, days: u32) -> Result<Older, StoreError> {
    let older = of.db.query_row(
        "SELECT COUNT(profile_id), COUNT(*) - COUNT(profile_id) FROM activity WHERE at < ?1",
        [kept_since(now, days)],
        |row| {
            Ok(Older {
                profiles: row.get(0)?,
                install: row.get(1)?,
            })
        },
    )?;
    Ok(older)
}

/// The newest line of `action`, whosever log it is in. A private item's line is never it
pub fn latest(of: &Read<'_>, action: &Action) -> Result<Option<Line>, StoreError> {
    // cast, as in `for_profile`: a damaged column hides the line
    let found = of.db.query_row(
        "SELECT id, profile_id FROM activity WHERE action = ?1
             AND NOT (IFNULL(CAST(action AS TEXT), '') = 'prep' AND IFNULL(CAST(item AS TEXT), '') = ?2)
             ORDER BY id DESC LIMIT 1",
        params![action.as_str(), PRIVATE],
        |row| Ok((row.get(0)?, row.get::<_, Option<i64>>(1)?)),
    );
    match found.optional()? {
        Some((id, profile)) => line(of, profile.map(ProfileId), id),
        None => Ok(None),
    }
}

/// An outside contact found: its number and whose log it is in, its line not opened yet
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Outside {
    pub id: i64,
    /// None: the accounts' log
    pub profile: Option<ProfileId>,
}

impl Outside {
    /// The line, opened; none where it was removed since. To be asked once the reader is known to see the profile's
    pub fn line(&self, of: &Read<'_>) -> Result<Option<Line>, StoreError> {
        line(of, self.profile, self.id)
    }
}

/// The newest outside contacts of every profile and of the install, from `since` to `until` where given, both included:
/// at most 5,000 (`outside.history`). Who may see which is the caller's
pub fn outside_lines(
    of: &Read<'_>,
    since: Option<i64>,
    until: Option<i64>,
) -> Result<Vec<Outside>, StoreError> {
    let mut statement = of.db.prepare(
        "SELECT id, profile_id FROM activity WHERE action = ?1 AND (?2 IS NULL OR at >= ?2)
             AND (?3 IS NULL OR at <= ?3) ORDER BY id DESC LIMIT ?4",
    )?;
    let asked = params![Action::Outside.as_str(), since, until, OUTSIDE];
    let found = statement.query_map(asked, |row| {
        Ok(Outside {
            id: row.get(0)?,
            profile: row.get::<_, Option<i64>>(1)?.map(ProfileId),
        })
    })?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// Who clears the lines of outside contacts, and when
#[derive(Clone, Copy)]
pub struct Clearing<'a> {
    pub at: i64,
    pub actor: Actor<'a>,
    pub ip: Option<&'a str>,
    /// As an [`Entry`]'s
    pub keep_days: Option<u32>,
    pub demo: bool,
}

/// How many lines of outside contacts went
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Cleared {
    /// Of every log
    pub contacts: i64,
    /// Of each profile's that had any, by number
    pub profiles: Vec<(ProfileId, i64)>,
}

/// How many lines [`clear_outside`] would remove
pub fn count_outside(of: &Read<'_>) -> Result<i64, StoreError> {
    Ok(of.db.query_row(
        "SELECT COUNT(*) FROM activity WHERE action = ?1",
        [Action::Outside.as_str()],
        |row| row.get(0),
    )?)
}

/// Removes every outside contact and the line of each, whosever log it is in, and writes what says so: one line in the
/// accounts' log, with how many lines went in all, and one in each profile's that lost any, with how many of its did
/// (`routes_outside.clear_log`): without the address, which is the admin's and not the profile's owners' to read. Where
/// there is no contact and no line, nothing is written
pub fn clear_outside(from: &Write<'_>, clearing: &Clearing<'_>) -> Result<Cleared, StoreError> {
    let db = from.db()?;
    let outside = Action::Outside.as_str();
    let mut cleared = Cleared::default();
    {
        let mut statement = db.prepare(
            "SELECT profile_id, COUNT(*) FROM activity WHERE action = ?1 GROUP BY profile_id ORDER BY profile_id",
        )?;
        let mut rows = statement.query([outside])?;
        while let Some(row) = rows.next()? {
            let whose: Option<i64> = row.get(0).map_err(|_| StoreError::Body {
                table: "activity",
                column: "profile_id",
            })?;
            let lines: i64 = row.get(1)?;
            cleared.contacts += lines;
            cleared
                .profiles
                .extend(whose.map(|profile| (ProfileId(profile), lines)));
        }
    }
    db.execute("DELETE FROM activity WHERE action = ?1", [outside])?;
    if contacts::clear(from)? == 0 && cleared.contacts == 0 {
        return Ok(cleared);
    }
    let own = cleared
        .profiles
        .iter()
        .map(|(profile, lines)| (Some(*profile), *lines));
    for (profile, lines) in [(None, cleared.contacts)].into_iter().chain(own) {
        let mut detail = Object::new();
        detail.insert("contacts", Value::Int(Int::Small(lines)));
        let line = Entry {
            at: clearing.at,
            profile,
            action: &Action::OutsideCleared,
            actor: clearing.actor,
            detail: Some(&KeptAscii(Value::Object(detail))),
            ip: clearing.ip.filter(|_| profile.is_none()),
            session: None,
            item: None,
            keep_days: clearing.keep_days,
            demo: clearing.demo,
        };
        log(from, &line)?;
    }
    Ok(cleared)
}

/// An account whose authenticator codes have stopped working
#[derive(Clone, PartialEq, Eq)]
pub struct Stopped {
    pub user: UserId,
    pub username: String,
    /// When its newest line says they did; none where no line does, as after a clean-up
    pub since: Option<i64>,
}

impl fmt::Debug for Stopped {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Stopped")
    }
}

/// The accounts with an authenticator and `wrong` wrong codes or more in a row, by username, each with the time of its
/// newest `2fa.stopped` line (`alerts.codes_stopped`). An [`Unsound`]'s number is the account's
pub fn codes_stopped(
    of: &Read<'_>,
    wrong: i64,
) -> Result<Vec<Result<Stopped, Unsound>>, StoreError> {
    fn unread(table: &'static str, column: &'static str) -> impl Fn(rusqlite::Error) -> StoreError {
        move |_| StoreError::Body { table, column }
    }
    let mut statement = of.db.prepare(
        "SELECT u.id, u.username, s.since, u.totp_fails FROM users u
             LEFT JOIN (SELECT actor_id, MAX(at) AS since FROM activity
                 WHERE profile_id IS NULL AND action = ?1 GROUP BY actor_id) s ON s.actor_id = u.id
             WHERE u.totp_secret IS NOT NULL AND u.totp_fails >= ?2 ORDER BY u.username COLLATE NOCASE, u.id",
    )?;
    let asked = params![Action::SecondStepStopped.as_str(), wrong];
    let found = statement.query_map(asked, |row| {
        let id = row.get(0)?;
        let stopped = || {
            row.get::<_, i64>(3)
                .map_err(unread("users", "totp_fails"))?;
            Ok(Stopped {
                user: UserId(id),
                username: row.get(1).map_err(unread("users", "username"))?,
                since: row.get(2).map_err(unread("activity", "at"))?,
            })
        };
        Ok(stopped().map_err(|error| Unsound { id, error }))
    })?;
    Ok(found.collect::<Result<_, _>>()?)
}

fn text(of: &str) -> Given {
    Given::Text(of.to_owned())
}

/// ` AND action IN (..)` for these, added to `held` with their values
fn among<'a>(
    held: &mut String,
    values: &mut Vec<Given>,
    actions: impl Iterator<Item = &'a Action>,
) {
    let before = values.len();
    values.extend(actions.map(|action| text(action.as_str())));
    let marks = vec!["?"; values.len() - before].join(", ");
    held.push_str(" AND action IN (");
    held.push_str(&marks);
    held.push(')');
}

/// A profile's lines, newest first, as `reader` may read them: at most `limit`, held to 1 to 500, and only those
/// numbered below `before` where it is given and not 0
pub fn for_profile(
    of: &Read<'_>,
    profile: ProfileId,
    reader: UserId,
    filter: &Filter,
    before: Option<i64>,
    limit: i64,
) -> Result<Vec<Listed>, StoreError> {
    // a private item's line is its writer's alone: nobody's once that account is removed. Cast, so that a damaged
    // column hides the line rather than shows that there is one
    let mut held = "profile_id = ? AND NOT (IFNULL(CAST(action AS TEXT), '') = 'prep' \
                    AND IFNULL(CAST(item AS TEXT), '') = ? AND actor_id IS NOT ?)"
        .to_owned();
    let mut values = vec![
        Given::Integer(profile.0),
        text(PRIVATE),
        Given::Integer(reader.0),
    ];
    if let Some(actor) = filter.actor {
        held.push_str(" AND actor_id = ?");
        values.push(Given::Integer(actor.0));
    }
    if let Some(group) = filter.group {
        among(&mut held, &mut values, group.actions().iter());
    }
    if let Some(action) = &filter.action {
        // (`FILTER_ALSO`) the clearing of a profile's outside entries, with them
        let also = (filter.also && *action == Action::Outside).then_some(&Action::OutsideCleared);
        among(&mut held, &mut values, [action].into_iter().chain(also));
    }
    page(of, Some(profile), held, values, before, limit)
}

/// The accounts' lines, those of no profile, newest first, as [`for_profile`] pages them
pub fn for_accounts(
    of: &Read<'_>,
    before: Option<i64>,
    limit: i64,
) -> Result<Vec<Listed>, StoreError> {
    let held = "profile_id IS NULL".to_owned();
    page(of, None, held, Vec::new(), before, limit)
}
