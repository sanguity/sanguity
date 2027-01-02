//! Who is a member of which profile, and what ends with their access

use std::collections::{BTreeMap, BTreeSet};

use rusqlite::{OptionalExtension, params};

use crate::error::StoreError;
use crate::rows::notices::optins;
use crate::rows::people::{RANK, Role, memberships, users};
use crate::rows::purge::{one_of_each, past_damage, together};
use crate::rows::sharing::{feeds, links};
use crate::rows::{ProfileId, Stored, UserId, integer, or_null, readable};
use crate::sealed::{Place, Sealed};
use crate::tx::{Read, Write};

/// The lowest role of the account `user` in the profile `profile`, each as a statement names it, as a number: 3 an
/// owner, 2 an editor, 1 a viewer, 0 where it is no member or no role of it reads. Read from the table itself
pub(crate) fn lowest(user: &str, profile: &str) -> String {
    format!(
        "IFNULL((SELECT MIN({RANK}) FROM memberships NOT INDEXED
             WHERE user_id = {user} AND profile_id = {profile}), 0)"
    )
}

/// What no longer has its person's access, as `server/accounts.py` ends it: a link not yet run out whose maker is no
/// owner who can sign in is revoked at `now`; a calendar feed and a notification opt-in go where their account is no
/// member or is switched off; a marker of what was seen goes where its account is no member. First, memberships alike
/// become the one of the lowest role that reads, and markers alike the newest
pub fn end_lost(into: &Write<'_>, now: i64) -> Result<(), StoreError> {
    one_of_each(into, "memberships", &format!("{RANK} NULLS LAST, rowid"))?;
    for table in ["latest_seen", "news_seen"] {
        one_of_each(into, table, "import_id DESC, at DESC, rowid")?;
    }
    links::stop_unowned(into, None, now)?;
    feeds::drop_without_access(into, None)?;
    optins::drop_without_access(into, None)?;
    let db = into.db()?;
    for table in ["latest_seen", "news_seen"] {
        db.execute(
            &format!(
                "DELETE FROM {table} NOT INDEXED WHERE NOT EXISTS(SELECT 1 FROM memberships AS m NOT INDEXED
                     WHERE m.user_id = {table}.user_id AND m.profile_id = {table}.profile_id)"
            ),
            [],
        )?;
    }
    Ok(())
}

/// What a setting's row holds that who made it is read from, each None where it doesn't read
pub struct Held {
    pub sealed: Option<Sealed<String>>,
    pub changed_by: Option<i64>,
}

/// The profile's setting of `key`, read from the table itself: None where there is none. Of two rows alike neither is
/// taken for it: nothing of it reads then
pub fn profile_setting(
    of: &Read<'_>,
    profile: ProfileId,
    key: &str,
) -> Result<Option<Held>, StoreError> {
    let (table, column) = ("settings", "sealed");
    let mut statement = of.db.prepare(
        "SELECT sealed, changed_by FROM settings NOT INDEXED
             WHERE profile_id = ?1 AND key = ?2 AND user_id IS NULL LIMIT 2",
    )?;
    let found = statement.query_map(params![profile.0, key], |row| {
        let place = Place { table, column };
        let sealed = <Option<Sealed<String>> as Stored>::take(row.get_ref(0)?, place);
        Ok(Held {
            sealed: sealed.flatten(),
            changed_by: or_null(row.get_ref(1)?, integer).flatten(),
        })
    })?;
    let mut found = found.collect::<Result<Vec<_>, _>>()?;
    if found.len() > 1 {
        return Ok(Some(Held {
            sealed: None,
            changed_by: None,
        }));
    }
    Ok(found.pop())
}

/// Removes the profile's setting of `key`, found in the table itself
pub fn clear_profile_setting(
    from: &Write<'_>,
    profile: ProfileId,
    key: &str,
) -> Result<(), StoreError> {
    from.db()?.execute(
        "DELETE FROM settings NOT INDEXED WHERE profile_id = ?1 AND key = ?2 AND user_id IS NULL",
        params![profile.0, key],
    )?;
    Ok(())
}

/// What a change of who has access writes to, and [`end_lost`] with it
const CHANGED: [&str; 9] = [
    "memberships",
    "users",
    "sessions",
    "devices",
    "share_links",
    "calendar_feeds",
    "notify_optins",
    "latest_seen",
    "news_seen",
];

/// `change`, with what is lost ended and `rest` run both before it, so that it brings back nothing left from before,
/// and after it: all or none, past an index that lacks a row or keeps one, and whatever the caller does with an error.
/// Says what `change` says
fn changed<E: From<StoreError>>(
    into: &Write<'_>,
    now: i64,
    change: impl Fn() -> Result<bool, StoreError>,
    rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    let damaged =
        |error: &StoreError| matches!(error, StoreError::Damaged | StoreError::Constraint);
    together(into, || {
        past_damage(into, &CHANGED, damaged, || end_lost(into, now))?;
        rest()?;
        let was = past_damage(into, &CHANGED, damaged, || {
            let was = change()?;
            end_lost(into, now)?;
            Ok::<_, StoreError>(was)
        })?;
        rest()?;
        Ok(was)
    })
}

/// Takes the account out of the profile and ends what is lost with it. Says whether it was a member: where it was none,
/// the caller has that to answer.
///
/// `rest` ends what is not the store's (`actions::access::end_lost_in`). It and [`end_lost`] run before the change and
/// after it, so `rest` has to find nothing to do where nothing is lost. `now` is the moment a link is revoked at: one
/// later than the caller's own leaves a link that runs out before it unrevoked. Who may ask, and that a profile keeps
/// an owner, are the caller's
pub fn remove_member<E: From<StoreError>>(
    from: &Write<'_>,
    profile: ProfileId,
    user: UserId,
    now: i64,
    rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    let change = || {
        let gone = from.db()?.execute(
            "DELETE FROM memberships NOT INDEXED WHERE user_id = ?1 AND profile_id = ?2",
            [user.0, profile.0],
        )?;
        Ok(gone > 0)
    };
    changed(from, now, change, rest)
}

/// Adds the account to the profile with `role`, or gives it that role where it is a member, with its marker of what's
/// new at the newest import; ends what was left from before, as [`remove_member`] does. Says whether it was a member
pub fn add_member<E: From<StoreError>>(
    into: &Write<'_>,
    profile: ProfileId,
    user: UserId,
    role: Role,
    now: i64,
    rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    let change = || {
        let given = into.db()?.execute(
            "UPDATE memberships NOT INDEXED SET role = ?3 WHERE user_id = ?1 AND profile_id = ?2",
            params![user.0, profile.0, role.as_str()],
        )?;
        if given == 0 {
            let new = memberships::New {
                user_id: user.0,
                role,
            };
            memberships::insert(into, profile, &new)?;
        }
        markers::start(into, user, profile, now)?;
        Ok(given > 0)
    };
    changed(into, now, change, rest)
}

/// Gives a member another role, and ends what is lost with the old one as [`remove_member`] does. Says whether it was a
/// member
pub fn set_role<E: From<StoreError>>(
    into: &Write<'_>,
    profile: ProfileId,
    user: UserId,
    role: Role,
    now: i64,
    rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    let change = || {
        let given = into.db()?.execute(
            "UPDATE memberships NOT INDEXED SET role = ?3 WHERE user_id = ?1 AND profile_id = ?2",
            params![user.0, profile.0, role.as_str()],
        )?;
        Ok(given > 0)
    };
    changed(into, now, change, rest)
}

/// Switches an account off or on, and ends what is lost as [`remove_member`] does. Switched off, its sessions and known
/// browsers go too; its sign-in tickets and its notification topic are the caller's. Says whether there is such an
/// account
pub fn set_disabled<E: From<StoreError>>(
    into: &Write<'_>,
    user: UserId,
    disabled: bool,
    now: i64,
    rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    let change = || {
        let db = into.db()?;
        let set = db.execute(
            "UPDATE users NOT INDEXED SET disabled = ?2 WHERE id = ?1",
            params![user.0, disabled],
        )?;
        if disabled {
            for table in ["sessions", "devices"] {
                let sql = format!("DELETE FROM {table} NOT INDEXED WHERE user_id = ?1");
                db.execute(&sql, [user.0])?;
            }
        }
        Ok(set > 0)
    };
    changed(into, now, change, rest)
}

/// Removes the account with every row of its own, its sessions and known browsers among them, and ends what is lost as
/// [`remove_member`] does. Its sign-in tickets are the caller's. Says whether there was such an account
pub fn delete_account<E: From<StoreError>>(
    from: &Write<'_>,
    user: UserId,
    now: i64,
    rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    changed(from, now, || users::delete(from, user), rest)
}

/// Whether the account has admin access (`accounts.is_admin`): an admin's, not switched off, and, once there is more
/// than one account, with a second step of its own or signed in with one at the provider in `session`
pub fn full_admin(of: &Read<'_>, user: UserId, session: Option<i64>) -> Result<bool, StoreError> {
    Ok(of.db.query_row(
        "SELECT EXISTS(SELECT 1 FROM users NOT INDEXED WHERE id = ?1 AND is_admin = 1 AND disabled = 0)
             AND (EXISTS(SELECT 1 FROM sessions NOT INDEXED WHERE id = ?2 AND user_id = ?1 AND idp_mfa = 1)
                 OR EXISTS(SELECT 1 FROM users NOT INDEXED WHERE id = ?1 AND totp_secret IS NOT NULL)
                 OR EXISTS(SELECT 1 FROM passkeys NOT INDEXED WHERE user_id = ?1)
                 OR (SELECT COUNT(*) FROM users NOT INDEXED) <= 1)",
        params![user.0, session],
        |row| row.get(0),
    )?)
}

/// Whether the account is an owner or an editor of the profile and is not switched off; of two memberships alike, the
/// lower role counts
pub fn may_change(of: &Read<'_>, user: UserId, profile: ProfileId) -> Result<bool, StoreError> {
    let role = lowest("?1", "?2");
    let sql = format!(
        "SELECT EXISTS(SELECT 1 FROM users NOT INDEXED WHERE id = ?1 AND disabled = 0) AND {role} >= 2"
    );
    Ok(of
        .db
        .query_row(&sql, [user.0, profile.0], |row| row.get(0))?)
}

/// The accounts that own the profile `profile`, as a statement names it: of memberships alike the lowest role counts
fn owners(profile: &str) -> String {
    format!(
        "SELECT user_id FROM memberships NOT INDEXED WHERE profile_id = {profile} GROUP BY user_id HAVING MIN({RANK}) = 3"
    )
}

/// How many accounts that aren't switched off own the profile, but for `without` (`db.active_owners`): of memberships
/// alike the lowest role counts, and an account whose switch doesn't read is none
pub fn active_owners(
    of: &Read<'_>,
    profile: ProfileId,
    without: Option<UserId>,
) -> Result<i64, StoreError> {
    let owners = owners("?1");
    let sql = format!(
        "SELECT COUNT(*) FROM users NOT INDEXED WHERE disabled = 0 AND id IS NOT ?2 AND id IN ({owners})"
    );
    let values = params![profile.0, without.map(|user| user.0)];
    Ok(of.db.query_row(&sql, values, |row| row.get(0))?)
}

/// The profiles that no account but this one could share or rename, were it gone (`accounts.sole_owned`): those it owns
/// that have no other active owner, by name, each with its name where that reads
pub fn sole_owned(
    of: &Read<'_>,
    user: UserId,
) -> Result<Vec<(ProfileId, Option<String>)>, StoreError> {
    let mut statement = of.db.prepare(&format!(
        "SELECT id, name FROM profiles NOT INDEXED
             WHERE id IN (SELECT profile_id FROM memberships NOT INDEXED WHERE user_id = ?1
                 GROUP BY profile_id HAVING MIN({RANK}) = 3)
             ORDER BY name COLLATE NOCASE, id"
    ))?;
    let found = statement.query_map([user.0], |row| {
        Ok((ProfileId(row.get(0)?), readable(row, 1)?))
    })?;
    let mut alone = Vec::new();
    for owned in found {
        let (profile, name) = owned?;
        if active_owners(of, profile, Some(user))? == 0 {
            alone.push((profile, name));
        }
    }
    Ok(alone)
}

/// The account's name, and no other column of it; None where there is no such account or it has none that reads
pub fn username(of: &Read<'_>, user: UserId) -> Result<Option<String>, StoreError> {
    let found = of
        .db
        .query_row(
            "SELECT username FROM users NOT INDEXED WHERE id = ?1",
            [user.0],
            |row| readable(row, 0),
        )
        .optional()?;
    Ok(found.flatten())
}

/// How many members the profile has
pub fn members(of: &Read<'_>, profile: ProfileId) -> Result<i64, StoreError> {
    Ok(of.db.query_row(
        "SELECT COUNT(*) FROM memberships NOT INDEXED WHERE profile_id = ?1",
        [profile.0],
        |row| row.get(0),
    )?)
}

fn numbers(of: &Read<'_>, sql: &str, key: &str) -> Result<Vec<i64>, StoreError> {
    let mut statement = of.db.prepare(sql)?;
    let found = statement.query_map([key], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// The profiles that have a setting of `key`
pub fn profiles_with(of: &Read<'_>, key: &str) -> Result<Vec<ProfileId>, StoreError> {
    let sql = "SELECT DISTINCT profile_id FROM settings NOT INDEXED
                   WHERE key = ?1 AND user_id IS NULL AND typeof(profile_id) = 'integer' ORDER BY profile_id";
    Ok(numbers(of, sql, key)?.into_iter().map(ProfileId).collect())
}

/// The `uid` of each profile each account is a member of
pub fn member_uids(of: &Read<'_>) -> Result<BTreeMap<UserId, BTreeSet<String>>, StoreError> {
    let mut statement = of.db.prepare(
        "SELECT m.user_id, p.uid FROM memberships AS m NOT INDEXED JOIN profiles AS p ON p.id = m.profile_id
             WHERE typeof(m.user_id) = 'integer'",
    )?;
    let found = statement.query_map([], |row| Ok((UserId(row.get(0)?), readable(row, 1)?)))?;
    let mut all: BTreeMap<UserId, BTreeSet<String>> = BTreeMap::new();
    for member in found {
        let (user, uid) = member?;
        all.entry(user).or_default().extend(uid);
    }
    Ok(all)
}

/// What each person has seen of a profile, by the imports there were
pub mod markers {
    use rusqlite::params;

    use crate::error::StoreError;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::Write;

    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Marker {
        /// `latest_seen`: the records looked at
        Records,
        /// `news_seen`: what's new, read
        News,
    }

    impl Marker {
        fn table(self) -> &'static str {
            match self {
                Self::Records => "latest_seen",
                Self::News => "news_seen",
            }
        }
    }

    /// The highest number of the profile `?2`'s imports; 0 where it has none
    const NEWEST: &str =
        "(SELECT IFNULL(MAX(id), 0) FROM imports NOT INDEXED WHERE profile_id = ?2)";

    /// A new member's marker of what's new, at the newest import; one they have already stays, also where an index lacks
    /// it
    pub fn start(
        into: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        now: i64,
    ) -> Result<(), StoreError> {
        let sql = format!(
            "INSERT OR IGNORE INTO news_seen(user_id, profile_id, import_id, at) SELECT ?1, ?2, {NEWEST}, ?3
                 WHERE NOT EXISTS(SELECT 1 FROM news_seen NOT INDEXED WHERE user_id = ?1 AND profile_id = ?2)"
        );
        into.db()?.execute(&sql, params![user.0, profile.0, now])?;
        Ok(())
    }

    /// Moves a marker up to `upto`: never back, and no further than the profile's newest import
    pub fn reach(
        into: &Write<'_>,
        marker: Marker,
        user: UserId,
        profile: ProfileId,
        upto: i64,
        now: i64,
    ) -> Result<(), StoreError> {
        let (db, table) = (into.db()?, marker.table());
        let there = format!("MIN(MAX(?3, 0), {NEWEST})");
        // found in the table itself: one that an index lacks is moved, and no second one added
        let moved = db.execute(
            &format!(
                "UPDATE {table} NOT INDEXED SET import_id = MAX(import_id, {there}), at = ?4
                     WHERE user_id = ?1 AND profile_id = ?2"
            ),
            params![user.0, profile.0, upto, now],
        )?;
        if moved == 0 {
            let sql = format!(
                "INSERT INTO {table}(user_id, profile_id, import_id, at) VALUES(?1, ?2, {there}, ?4)"
            );
            db.execute(&sql, params![user.0, profile.0, upto, now])?;
        }
        Ok(())
    }
}
