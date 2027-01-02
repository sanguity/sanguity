//! Accounts and sharing: who may sign in, what keeps them signed in, and who may see whose records.
//!
//! - A table of one person's rows takes their number first (`profile user_id`): no row of another's is read, changed or
//!   removed by its own number. `memberships`, `share_links` and `calendar_feeds` take the profile.
//! - `users` and `profiles` are the install's: their functions are for an admin's code and the start's, or are given the
//!   number of the account or profile the caller has already been let at.
//! - A token or a code, and the hash of one, is a [`Secret`]; the hash of a password is a [`PwHash`]. Nothing here asks
//!   who the caller is: that is `actions`'.
//! - Where a rule goes with a table (used once, never again, one person's), only the functions that keep it are handed
//!   on.

use std::hint::black_box;

use pycompat::json::Value;
use rusqlite::OptionalExtension;
use rusqlite::types::{Value as Given, ValueRef};
use vault::key::DataKey;
use zeroize::Zeroizing;

use super::{Cell, Plain, ProfileId, Stored, UserId, private, table};
use crate::error::StoreError;
use crate::sealed::{BadBody, Body, Place, Sealed, Style};
use crate::tx::Read;

/// A hash, a token or a code, as stored. It has no `Debug`, is cleared as it is dropped, and is compared in constant
/// time where the two are as long
pub struct Secret(Zeroizing<String>);

impl Secret {
    pub fn new(text: &str) -> Self {
        Self(Zeroizing::new(text.to_owned()))
    }

    /// Whether `given` is this one. Never where this one is empty
    pub fn matches(&self, given: &str) -> bool {
        let same = black_box(vault::password::same(self.0.as_bytes(), given.as_bytes()));
        // an empty one is nobody's
        same & !self.0.is_empty()
    }

    /// The text itself, for the caller that names a row by it or checks a password against it. Never for a log, an
    /// error or an answer
    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl PartialEq for Secret {
    fn eq(&self, other: &Self) -> bool {
        self.matches(&other.0)
    }
}

impl private::Held for Secret {}
impl private::Held for Option<Secret> {}

impl Cell for Secret {
    type Given<'g> = &'g str;
}

impl Stored for Secret {
    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        String::take(found, place).map(|text| Self(Zeroizing::new(text)))
    }

    fn give(given: &str, _key: &DataKey, _place: Place) -> Result<Given, StoreError> {
        Ok(Self::value(given))
    }
}

impl Plain for Secret {
    fn value(given: &str) -> Given {
        Given::Text(given.to_owned())
    }
}

impl Cell for Option<Secret> {
    type Given<'g> = Option<&'g str>;
}

impl Stored for Option<Secret> {
    #[cfg(test)]
    const NULLABLE: bool = true;

    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        match found {
            ValueRef::Null => Some(None),
            found => Secret::take(found, place).map(Some),
        }
    }

    fn give(given: Option<&str>, _key: &DataKey, _place: Place) -> Result<Given, StoreError> {
        Ok(given.map_or(Given::Null, Secret::value))
    }
}

/// `users.pw_hash`: what a password is checked against, by `vault::password`. It has no `Debug` and no comparison of its
/// own
pub struct PwHash(Zeroizing<String>);

impl PwHash {
    /// The text itself, for the check of a password. Never for a log, an error or an answer
    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl private::Held for PwHash {}

impl Cell for PwHash {
    type Given<'g> = &'g str;
}

impl Stored for PwHash {
    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        String::take(found, place).map(|text| Self(Zeroizing::new(text)))
    }

    fn give(given: &str, _key: &DataKey, _place: Place) -> Result<Given, StoreError> {
        Ok(Given::Text(given.to_owned()))
    }
}

/// The secret of a second sign-in step, as sealed in `users.totp_secret` and `totp_pending`. It has no `Debug`, and is
/// cleared as it is dropped
pub struct Totp(pub Secret);

impl Body for Totp {
    const STYLE: Style = Style::Text;

    fn read(v: Value) -> Result<Self, BadBody> {
        match v {
            Value::Str(text) => Ok(Self(Secret(Zeroizing::new(text)))),
            _ => Err(BadBody),
        }
    }

    fn write(&self) -> Value {
        Value::Str(self.0.expose().to_owned())
    }
}

/// `users.totp_secret`: whether signing in asks for a code. [`SecondStep::Off`] is a column that holds nothing.
/// Anything else is [`SecondStep::On`], also where it can't be opened: opening it then says why, of a second step that
/// is there. Whether an account has any second step is [`has_second_step`]
pub enum SecondStep {
    Off,
    On(Sealed<Totp>),
}

impl private::Held for SecondStep {}

impl Cell for SecondStep {
    /// None takes the second step away
    type Given<'g> = Option<&'g Totp>;
}

impl Stored for SecondStep {
    const STYLE: Option<Style> = Some(Style::Text);
    #[cfg(test)]
    const NULLABLE: bool = true;

    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        let held = <Option<Sealed<Totp>> as Stored>::take(found, place)?;
        Some(held.map_or(Self::Off, Self::On))
    }

    fn give(given: Option<&Totp>, key: &DataKey, place: Place) -> Result<Given, StoreError> {
        <Option<Sealed<Totp>> as Stored>::give(given, key, place)
    }
}

/// What a member may do with a profile (`memberships.role`). A column that holds anything else is not read
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    Owner,
    Editor,
    Viewer,
}

impl Role {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Owner => "owner",
            Self::Editor => "editor",
            Self::Viewer => "viewer",
        }
    }
}

impl private::Held for Role {}

impl Cell for Role {
    type Given<'g> = Role;
}

impl Stored for Role {
    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        let held = String::take(found, place)?;
        let all = [Self::Owner, Self::Editor, Self::Viewer];
        all.into_iter().find(|role| role.as_str() == held)
    }

    fn give(given: Role, _key: &DataKey, _place: Place) -> Result<Given, StoreError> {
        Ok(Given::Text(given.as_str().to_owned()))
    }
}

// bytes (`passkeys.public_key`)
impl private::Held for Vec<u8> {}

impl Cell for Vec<u8> {
    type Given<'g> = &'g [u8];
}

impl Stored for Vec<u8> {
    fn take(found: ValueRef<'_>, _place: Place) -> Option<Self> {
        match found {
            ValueRef::Blob(bytes) => Some(bytes.to_vec()),
            _ => None,
        }
    }

    fn give(given: &[u8], _key: &DataKey, _place: Place) -> Result<Given, StoreError> {
        Ok(Given::Blob(given.to_vec()))
    }
}

table! {
    TABLES:

    /// Who may see a profile, and do what. Removing one takes the member's private visit items with it (schema.sql).
    /// After one goes, and before access is given to anyone, 0.4.2's `accounts.end_lost_access` revokes the share links
    /// whose maker is no longer an owner and removes the feeds, opt-ins, markers and saved views: the caller does the
    /// same in the same write
    memberships {
        key user_id: i64 = i64;
        profile profile_id: i64;
        cols {
            Role role: Role,
        }
    }

    /// A signed-in browser
    sessions {
        key id: i64;
        profile user_id: i64;
        cols {
            TokenHash token_hash: Secret,
            Created created: i64,
            LastSeen last_seen: i64,
            Expires expires: i64,
            Ip ip: Option<String>,
            Agent agent: Option<String>,
            VerifiedAt verified_at: Option<i64>,
            IdpMfa idp_mfa: bool,
            SteppedAt stepped_at: Option<i64>,
            DeviceHash device_hash: Option<Secret>,
        }
    }

    /// A browser an account has signed in on
    devices {
        key token_hash: Secret = Secret;
        profile user_id: i64;
        cols {
            Created created: i64,
            LastSeen last_seen: i64,
        }
    }

    passkeys {
        key id: i64 = Option<i64>;
        profile user_id: i64;
        cols {
            CredentialId credential_id: String,
            PublicKey public_key: Vec<u8>,
            SignCount sign_count: i64,
            RpId rp_id: String,
            Name name: String,
            Transports transports: Option<String>,
            Created created: i64,
            LastUsed last_used: Option<i64>,
        }
    }

    /// An account at a sign-in provider
    oidc_identities {
        key id: i64 = Option<i64>;
        profile user_id: i64;
        cols {
            Issuer issuer: String,
            Subject subject: String,
            Name name: Option<Sealed<String>>,
            Created created: i64,
            LastUsed last_used: Option<i64>,
            LinkedBy linked_by: Option<i64>,
        }
    }
}

/// A role as a number, in a statement: the more it lets a person do, the higher; NULL where it doesn't read, so that of
/// rows alike the lowest that reads counts
pub(crate) const RANK: &str =
    "CASE role WHEN 'owner' THEN 3 WHEN 'editor' THEN 2 WHEN 'viewer' THEN 1 END";

/// What the account may do with the profile; None where it is no member. Takes each number as what it is, where
/// [`memberships::get`] takes the account's as the row's key. Read from the table itself, so that no entry an index has
/// kept of a removed row counts; of two rows alike, the lower role that reads
pub fn role_of(
    of: &Read<'_>,
    user: UserId,
    profile: ProfileId,
) -> Result<Option<Role>, StoreError> {
    let (table, column) = ("memberships", "role");
    let sql = format!(
        "SELECT role FROM memberships NOT INDEXED WHERE user_id = ?1 AND profile_id = ?2 ORDER BY {RANK} NULLS LAST LIMIT 1"
    );
    let found = of.db.query_row(&sql, [user.0, profile.0], |row| {
        let place = Place { table, column };
        Ok(<Role as Stored>::take(row.get_ref(0)?, place))
    });
    let unread = StoreError::Body { table, column };
    found.optional()?.map(|role| role.ok_or(unread)).transpose()
}

/// The names in the settings (`uid`) of the profiles the account is a member of; of every profile for `None`
pub fn uids_of(of: &Read<'_>, user: Option<UserId>) -> Result<Vec<String>, StoreError> {
    let mut statement = of.db.prepare(
        "SELECT p.uid FROM profiles AS p NOT INDEXED WHERE typeof(p.uid) = 'text'
             AND (?1 IS NULL OR EXISTS(SELECT 1 FROM memberships WHERE user_id = ?1 AND profile_id = p.id))",
    )?;
    let found = statement.query_map([user.map(|user| user.0)], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// Whether the account is an admin's and not disabled. No other column is read
pub fn is_admin(of: &Read<'_>, user: UserId) -> Result<bool, StoreError> {
    Ok(of.db.query_row(
        "SELECT EXISTS(SELECT 1 FROM users NOT INDEXED WHERE id = ?1 AND is_admin = 1 AND disabled = 0)",
        [user.0],
        |row| row.get(0),
    )?)
}

/// Whether signing in to the account takes a second step: a secret for codes, or a passkey. Neither is read, so one
/// that can't be is there all the same
pub fn has_second_step(of: &Read<'_>, user: UserId) -> Result<bool, StoreError> {
    Ok(of.db.query_row(
        "SELECT EXISTS(SELECT 1 FROM users NOT INDEXED WHERE id = ?1 AND totp_secret IS NOT NULL)
             OR EXISTS(SELECT 1 FROM passkeys NOT INDEXED WHERE user_id = ?1)",
        [user.0],
        |row| row.get(0),
    )?)
}

/// The accounts: the install's. An account is named by a [`UserId`](super::UserId), never by a profile's number:
///
/// ```compile_fail
/// use store::rows::ProfileId;
/// use store::rows::people::users;
/// fn swapped(read: &store::tx::Read<'_>) {
///     let _ = users::get(read, ProfileId(1));
/// }
/// ```
///
/// After an account goes, and before access is given to anyone, 0.4.2's
/// `accounts.end_lost_access` revokes the share links whose maker is no longer an owner and removes the feeds, opt-ins,
/// markers and saved views (`server/accounts.py`): the caller of [`users::delete`] does the same in the same write
pub mod users {
    pub use crate::rows::held::users::{Change, New, Row, all};

    use rusqlite::{OptionalExtension, params};

    use super::{SecondStep, Totp};
    use crate::error::StoreError;
    use crate::rows::held::users as table;
    use crate::rows::purge::{self, Whose};
    use crate::rows::{Stored, UserId};
    use crate::sealed::{Place, Sealed};
    use crate::tx::{Read, Write};

    /// The account
    pub fn get(of: &Read<'_>, user: UserId) -> Result<Option<Row>, StoreError> {
        table::get(of, user.0)
    }

    /// Makes an account and returns its number
    pub fn insert(into: &Write<'_>, new: &New<'_>) -> Result<UserId, StoreError> {
        table::insert(into, new).map(UserId)
    }

    /// Writes the columns named, and says whether there is such an account
    pub fn update(
        into: &Write<'_>,
        user: UserId,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        table::update(into, user.0, changes)
    }

    /// Turns the second step on: only where the account has none, and the secret waiting to be confirmed is this very
    /// one. The secret is set, nothing waits any more, `step` is the last one used and no code is counted as wrong; says
    /// whether it did. `Body` where what waits can't be read
    pub fn start_second_step(
        into: &Write<'_>,
        user: UserId,
        secret: &Totp,
        step: i64,
    ) -> Result<bool, StoreError> {
        let (table, column) = ("users", "totp_pending");
        let place = Place { table, column };
        let unread = StoreError::Body { table, column };
        let db = into.db()?;
        let waiting = db
            .query_row(
                "SELECT totp_pending FROM users WHERE id = ?1 AND totp_secret IS NULL",
                [user.0],
                |row| {
                    Ok(<Option<Sealed<Totp>> as Stored>::take(
                        row.get_ref(0)?,
                        place,
                    ))
                },
            )
            .optional()?;
        let Some(waiting) = waiting else {
            return Ok(false);
        };
        let Some(waiting) = waiting.ok_or(unread.clone())? else {
            return Ok(false);
        };
        let waiting = into.open(&waiting).map_err(|_| unread)?;
        // what waits is the secret and, after an `@`, when it was made (`main.pending_key`)
        let text = waiting.0.expose();
        let kept = text.split_once('@').map_or(text, |(kept, _)| kept);
        if !secret.0.matches(kept) {
            return Ok(false);
        }
        let column = "totp_secret";
        let place = Place { table, column };
        let sealed = <SecondStep as Stored>::give(Some(secret), into.keys.current(), place)?;
        let started = db.execute(
            "UPDATE users SET totp_secret = ?2, totp_pending = NULL, totp_last_step = ?3, totp_fails = 0
                 WHERE id = ?1 AND totp_secret IS NULL",
            params![user.0, sealed, step],
        )?;
        Ok(started > 0)
    }

    /// Takes the authenticator away: the secret, the one waiting, the last step and the count of wrong codes. No value
    /// is read, so it does so also where they are damaged; says whether there is such an account. The recovery codes,
    /// the passkeys and the sessions are the caller's to remove (`accounts.turn_off_2fa`)
    pub fn end_second_step(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        let ended = into.db()?.execute(
            "UPDATE users SET totp_secret = NULL, totp_pending = NULL, totp_last_step = 0, totp_fails = 0 WHERE id = ?1",
            [user.0],
        )?;
        Ok(ended > 0)
    }

    /// Counts a code that is about to be checked, and says how many were tried since the last right one, this one among
    /// them. None, with nothing counted, where `most` were made or there is no such account: no code is checked then.
    /// `Body` where the count is no whole number
    pub fn code_try(into: &Write<'_>, user: UserId, most: i64) -> Result<Option<i64>, StoreError> {
        let db = into.db()?;
        let counted = db
            .query_row(
                "UPDATE users SET totp_fails = totp_fails + 1
                     WHERE id = ?1 AND typeof(totp_fails) = 'integer' AND totp_fails < ?2 RETURNING totp_fails",
                [user.0, most],
                |row| row.get(0),
            )
            .optional()?;
        if counted.is_none() {
            let damaged: bool = db.query_row(
                "SELECT EXISTS(SELECT 1 FROM users WHERE id = ?1 AND typeof(totp_fails) <> 'integer')",
                [user.0],
                |row| row.get(0),
            )?;
            if damaged {
                let (table, column) = ("users", "totp_fails");
                return Err(StoreError::Body { table, column });
            }
        }
        Ok(counted)
    }

    /// Starts the count of wrong codes again, after a recovery code; says whether there is such an account
    pub fn code_right(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        let started = into
            .db()?
            .execute("UPDATE users SET totp_fails = 0 WHERE id = ?1", [user.0])?;
        Ok(started > 0)
    }

    /// Removes the account and every row that is its own, and says whether there was one. What the schema keeps with no
    /// account stays. `Damaged`, with nothing removed, where a row of its own can't be
    pub fn delete(from: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        purge::all(from, Whose::Account(user.0), || Ok(()))
    }

    /// Takes the step of a code as used, if it is later than the last one, and clears the count of wrong codes; says
    /// whether it did. A code is good only where this answers `true`
    pub fn step(into: &Write<'_>, user: UserId, step: i64) -> Result<bool, StoreError> {
        let taken = into.db()?.execute(
            "UPDATE users SET totp_last_step = ?2, totp_fails = 0 WHERE id = ?1 AND totp_last_step < ?2",
            [user.0, step],
        )?;
        Ok(taken > 0)
    }
}

/// Whose records there are: the install's table. A profile is named by a [`ProfileId`](super::ProfileId), never by an
/// account's number:
///
/// ```compile_fail
/// use store::rows::UserId;
/// use store::rows::people::profiles;
/// fn swapped(read: &store::tx::Read<'_>) {
///     let _ = profiles::get(read, UserId(1));
/// }
/// ```
///
/// After a profile goes that came from a setup build, `meta`'s
/// `build_unlinked` is set (`server/profiles.py`), or the build can bring the records back at the next start: the caller
/// of [`profiles::delete`] does that in the same write
pub mod profiles {
    pub use crate::rows::held::profiles::{Change, New, Row, all};

    use rusqlite::OptionalExtension;
    use rusqlite::types::Value;

    use crate::error::StoreError;
    use crate::rows::ProfileId;
    use crate::rows::held::profiles as table;
    use crate::rows::purge::{self, Whose};
    use crate::rows::readable;
    use crate::tx::{Read, Write};

    /// The profile
    pub fn get(of: &Read<'_>, profile: ProfileId) -> Result<Option<Row>, StoreError> {
        table::get(of, profile.0)
    }

    /// Whether there is such a profile, read from its number alone
    pub fn is_there(of: &Read<'_>, profile: ProfileId) -> Result<bool, StoreError> {
        Ok(of.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM profiles NOT INDEXED WHERE id = ?1)",
            [profile.0],
            |row| row.get(0),
        )?)
    }

    /// The profile's `records_rev`, and no other column of it; None where there is no such profile
    pub fn records_rev(of: &Read<'_>, profile: ProfileId) -> Result<Option<i64>, StoreError> {
        let found = of
            .db
            .query_row(
                "SELECT records_rev FROM profiles NOT INDEXED WHERE id = ?1",
                [profile.0],
                |row| row.get::<_, Value>(0),
            )
            .optional()?;
        match found {
            Some(Value::Integer(rev)) => Ok(Some(rev)),
            Some(_) => Err(StoreError::Body {
                table: "profiles",
                column: "records_rev",
            }),
            None => Ok(None),
        }
    }

    /// Makes a profile and returns its number
    pub fn insert(into: &Write<'_>, new: &New<'_>) -> Result<ProfileId, StoreError> {
        table::insert(into, new).map(ProfileId)
    }

    /// Writes the columns named, and says whether there is such a profile
    pub fn update(
        into: &Write<'_>,
        profile: ProfileId,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        table::update(into, profile.0, changes)
    }

    /// Removes the profile, every row that is its own, and its folder once that is saved; says whether there was one.
    /// Where there was none, no folder is touched. `Damaged`, with nothing removed, where a row of its own can't be
    pub fn delete(from: &Write<'_>, profile: ProfileId) -> Result<bool, StoreError> {
        purge::all(from, Whose::Profile(profile.0), || {
            from.delete_profile_folder(profile)
        })
    }

    /// Removes the profile's rows of every table but those of `keep`; the profile itself stays, with its folder
    pub fn clear(from: &Write<'_>, profile: ProfileId, keep: &[&str]) -> Result<(), StoreError> {
        purge::emptied(from, profile.0, keep)
    }

    /// The tables a profile can be emptied of, each by its name
    pub fn emptied_tables(of: &Read<'_>) -> Result<Vec<String>, StoreError> {
        let mut statement = of.db.prepare(
            "SELECT m.name FROM sqlite_schema AS m, pragma_table_info(m.name) AS c
                 WHERE m.type = 'table' AND c.name = 'profile_id' ORDER BY m.name",
        )?;
        let found = statement.query_map([], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// What is said and done of a profile that is renamed or deleted, each read by itself
    #[derive(Clone, PartialEq, Eq)]
    pub struct About {
        /// None where it doesn't read as text
        pub name: Option<String>,
        /// It had the setup build's records, and has an import of the build's now
        pub built: bool,
        pub linked_build: bool,
        /// What a person's saved views name it by
        pub uid: Option<String>,
    }

    /// [`About`] the profile; None where there is none
    pub fn about(of: &Read<'_>, profile: ProfileId) -> Result<Option<About>, StoreError> {
        let found = of.db.query_row(
            "SELECT name, uid, IFNULL(linked_build, 0) <> 0,
                     EXISTS(SELECT 1 FROM imports NOT INDEXED WHERE profile_id = ?1 AND origin = 'build')
                 FROM profiles NOT INDEXED WHERE id = ?1",
            [profile.0],
            |row| {
                let linked_build: bool = row.get(2)?;
                Ok(About {
                    name: readable(row, 0)?,
                    uid: readable(row, 1)?,
                    linked_build,
                    built: linked_build && row.get(3)?,
                })
            },
        );
        Ok(found.optional()?)
    }

    fn texts(of: &Read<'_>, sql: &str) -> Result<Vec<(ProfileId, Option<String>)>, StoreError> {
        let mut statement = of.db.prepare(sql)?;
        let found =
            statement.query_map([], |row| Ok((ProfileId(row.get(0)?), readable(row, 1)?)))?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// Every profile's name, by its number; None for one that doesn't read
    pub fn names(of: &Read<'_>) -> Result<Vec<(ProfileId, Option<String>)>, StoreError> {
        texts(of, "SELECT id, name FROM profiles NOT INDEXED ORDER BY id")
    }

    /// The summary each profile's row names, by its number
    pub fn watch_files(of: &Read<'_>) -> Result<Vec<(ProfileId, Option<String>)>, StoreError> {
        texts(
            of,
            "SELECT id, watch_file FROM profiles NOT INDEXED ORDER BY id",
        )
    }

    /// The uid of every profile there is
    pub fn uids(of: &Read<'_>) -> Result<Vec<(ProfileId, Option<String>)>, StoreError> {
        texts(of, "SELECT id, uid FROM profiles NOT INDEXED ORDER BY id")
    }

    /// The files of the profile's pictures: its journal's, and the fronts and backs of its insurance cards
    pub fn pictures(
        of: &Read<'_>,
        profile: ProfileId,
    ) -> Result<(Vec<String>, Vec<String>), StoreError> {
        let listed = |sql: &str| -> Result<Vec<String>, StoreError> {
            let mut statement = of.db.prepare(sql)?;
            let found = statement.query_map([profile.0], |row| readable(row, 0))?;
            let found = found.collect::<Result<Vec<_>, _>>()?;
            Ok(found.into_iter().flatten().collect())
        };
        let journal = listed("SELECT file FROM journal_photos NOT INDEXED WHERE profile_id = ?1")?;
        let cards = listed(
            "SELECT front FROM insurance_plans NOT INDEXED WHERE profile_id = ?1
                 UNION ALL SELECT back FROM insurance_plans NOT INDEXED WHERE profile_id = ?1",
        )?;
        Ok((journal, cards))
    }

    /// Moves the count of profiles' numbers to `top` or past it, so that no new one is given a number up to it
    pub fn count_past(into: &Write<'_>, top: i64) -> Result<(), StoreError> {
        crate::profiles::count_past(into.db()?, top)
    }
}

/// The recovery codes of an account
pub mod recovery_codes {
    pub use crate::rows::held::recovery_codes::{New, Row, delete, get, insert, of_user};

    use rusqlite::params;

    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::tx::Write;

    /// Uses the code, if it is the account's and was never used; says whether it did
    pub fn spend(into: &Write<'_>, user: UserId, hash: &str, now: i64) -> Result<bool, StoreError> {
        let used = into.db()?.execute(
            "UPDATE recovery_codes SET used_at = ?3 WHERE user_id = ?1 AND code_hash = ?2 AND used_at IS NULL",
            params![user.0, hash, now],
        )?;
        Ok(used > 0)
    }
}

/// The share links of a profile, as rows. A route uses [`crate::rows::sharing::links`], which asks for the maker's access
/// and holds the limits; nothing here does
pub mod share_links {
    pub use crate::rows::held::share_links::{
        Change, New, Row, delete, get, insert, of_profile, update,
    };

    use rusqlite::params;

    use crate::error::StoreError;
    use crate::rows::ProfileId;
    use crate::tx::Write;

    /// Revokes the profile's link, in `name` or in no one's, and says whether it did: not where it is revoked already
    pub fn revoke(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
        name: Option<&str>,
    ) -> Result<bool, StoreError> {
        let revoked = into.db()?.execute(
            "UPDATE share_links SET revoked = ?3, revoked_name = ?4 WHERE id = ?1 AND profile_id = ?2 AND revoked IS NULL",
            params![id, profile.0, now, name],
        )?;
        Ok(revoked > 0)
    }
}

/// The calendar feeds of a profile, for an owner of it: a member's own feed is changed through [`own_feeds`]. A route
/// uses [`crate::rows::sharing::feeds`], which asks for each person's access; nothing here does
pub mod calendar_feeds {
    pub use crate::rows::held::calendar_feeds::{New, Row, delete, get, insert, of_profile};
}

/// One person's own feed of a profile, by both
pub mod own_feeds {
    pub use crate::rows::held::calendar_feeds::{Change, Row};

    use rusqlite::OptionalExtension;

    use crate::error::StoreError;
    use crate::rows::held::calendar_feeds as table;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::{Read, Write};

    fn number(of: &Read<'_>, profile: ProfileId, user: UserId) -> Result<Option<i64>, StoreError> {
        let found = of.db.query_row(
            "SELECT id FROM calendar_feeds WHERE profile_id = ?1 AND user_id = ?2",
            [profile.0, user.0],
            |row| row.get(0),
        );
        Ok(found.optional()?)
    }

    /// The person's feed
    pub fn get(of: &Read<'_>, profile: ProfileId, user: UserId) -> Result<Option<Row>, StoreError> {
        match number(of, profile, user)? {
            Some(id) => table::get(of, profile, id),
            None => Ok(None),
        }
    }

    /// Changes the person's feed, and says whether they had one
    pub fn change(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        match number(into, profile, user)? {
            Some(id) => table::update(into, profile, id, changes),
            None => Ok(false),
        }
    }

    /// Removes the person's feed, and says whether they had one
    pub fn remove(from: &Write<'_>, profile: ProfileId, user: UserId) -> Result<bool, StoreError> {
        match number(from, profile, user)? {
            Some(id) => table::delete(from, profile, id),
            None => Ok(false),
        }
    }
}

/// The sign-ins that failed: added, counted and dropped by age, and never changed
pub mod own_failures {
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::rows::held::signin_failures as table;
    use crate::tx::{Read, Write};

    /// Notes one, of an account or of none
    pub fn add(
        into: &Write<'_>,
        user: Option<UserId>,
        at: i64,
        ip: Option<&str>,
        step: Option<&str>,
    ) -> Result<(), StoreError> {
        let new = table::New {
            rowid: None,
            at,
            ip,
            step,
        };
        table::insert(into, user, &new)?;
        Ok(())
    }

    /// How many there were after `since`
    pub fn count_since(of: &Read<'_>, since: i64) -> Result<i64, StoreError> {
        Ok(of.db.query_row(
            "SELECT COUNT(*) FROM signin_failures WHERE at > ?1",
            [since],
            |row| row.get(0),
        )?)
    }

    /// Drops those before `before`, and says how many
    pub fn prune(from: &Write<'_>, before: i64) -> Result<usize, StoreError> {
        let dropped = from
            .db()?
            .execute("DELETE FROM signin_failures WHERE at < ?1", [before])?;
        Ok(dropped)
    }
}

#[cfg(test)]
#[path = "../../tests/unit/people.rs"]
mod tests;
