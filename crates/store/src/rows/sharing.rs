//! Share links and calendar feeds, by their token's hash, with their maker's access
//!
//! - Who may ask is the caller's: an owner for a profile's links, a member for a feed of their own. Whoever holds a
//!   token is let in by [`links::find`] and [`feeds::find`] alone, which ask for the maker's access in the same
//!   statement: one whose maker lost it, was disabled or was removed opens nothing.
//! - A token's hash is given as a [`Secret`](super::people::Secret), and no answer holds one.
//! - What access took with it ends for good, so that giving it back doesn't bring it back: [`links::stop_unowned`] and
//!   [`feeds::drop_without_access`], after access is taken away and before it is given (`accounts.end_lost_access`).

use rusqlite::{Params, Row};

pub use super::install::job_queue::Unsound;
use crate::error::StoreError;
use crate::tx::Read;

/// Each row that `sql` finds, its first column the row's number: one that can't be read is said in its place
pub(super) fn each<R>(
    of: &Read<'_>,
    sql: &str,
    values: impl Params,
    read: impl Fn(&Row<'_>) -> Result<R, StoreError>,
) -> Result<Vec<Result<R, Unsound>>, StoreError> {
    let mut statement = of.db.prepare(sql)?;
    let rows = statement.query_map(values, |row| {
        let id = row.get(0)?;
        Ok(read(row).map_err(|error| Unsound { id, error }))
    })?;
    Ok(rows.collect::<Result<_, _>>()?)
}

/// A `Debug` that says the type and nothing of what it holds
macro_rules! unsaid {
    ($($name:ident $(<$of:lifetime>)?),+) => {
        $(
            impl std::fmt::Debug for $name $(<$of>)? {
                fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                    f.write_str(stringify!($name))
                }
            }
        )+
    };
}
pub(super) use unsaid;

/// The links that show part of a profile to whoever holds one (`share_links.py`)
pub mod links {
    use rusqlite::{OptionalExtension, Row, params};

    use super::{Unsound, each};
    use crate::activity::named;
    use crate::error::StoreError;
    use crate::rows::people::{Secret, share_links as table};
    use crate::rows::{Cells, ProfileId, UserId};
    use crate::sealed::{Kept, Sealed};
    use crate::tx::{Read, Write};

    named! {
        /// How a link stands. `MakerNotOwner`: its maker is no longer an active owner of the profile, or it was stopped
        /// for that
        State {
            Active = "active",
            Expired = "expired",
            Revoked = "revoked",
            MakerNotOwner = "maker_not_owner",
        }
    }

    /// A link as its owners see it
    pub struct Link {
        pub id: i64,
        pub profile: ProfileId,
        /// None: the account was removed
        pub maker: Option<UserId>,
        /// The maker's name as it was made
        pub maker_name: String,
        pub label: Option<Sealed<String>>,
        pub scope: Sealed<Kept>,
        pub created: i64,
        pub expires: i64,
        pub revoked: Option<i64>,
        /// None, where it is revoked: it was stopped with its maker's access
        pub revoked_by: Option<String>,
        pub views: i64,
        pub last_viewed: Option<i64>,
        /// It may be opened through the sharing port
        pub internet: bool,
        /// As of the time asked for
        pub state: State,
    }

    /// A link that opens, and the name of the profile it shows
    pub struct Opened {
        pub link: Link,
        pub profile_name: String,
    }

    /// What a link is made of
    pub struct New<'a> {
        pub maker: UserId,
        pub maker_name: &'a str,
        pub hash: &'a Secret,
        /// An empty one is none
        pub label: Option<&'a str>,
        pub scope: &'a Kept,
        pub created: i64,
        pub expires: i64,
        pub internet: bool,
    }

    /// A link just revoked
    pub struct Ended {
        pub label: Option<Sealed<String>>,
    }

    unsaid!(Link, Opened, New<'_>, Ended);

    /// The maker of the link `l` is an active owner of its profile
    const MAKER_OWNS: &str = "EXISTS(SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id
        WHERE m.user_id = l.created_by AND m.profile_id = l.profile_id AND m.role = 'owner' AND u.disabled = 0)";

    /// What [`read`] reads, in its order
    const COLUMNS: &str =
        "l.id, l.profile_id, l.created_by, l.created_name, l.label, l.scope, l.created, l.expires,
        l.revoked, l.revoked_name, l.views, l.last_viewed, l.internet";

    /// An empty text is no label, as a NULL is
    fn said(label: Option<Sealed<String>>) -> Option<Sealed<String>> {
        label.filter(|label| label.stored() != Some(""))
    }

    /// The link of a row of [`COLUMNS`] and, after them, [`MAKER_OWNS`]
    fn read(row: &Row<'_>, now: i64) -> Result<Link, StoreError> {
        let mut cells = Cells::new("share_links", row);
        let mut link = Link {
            id: cells.next("id")?,
            profile: ProfileId(cells.next("profile_id")?),
            maker: cells.next::<Option<i64>>("created_by")?.map(UserId),
            maker_name: cells.next("created_name")?,
            label: said(cells.next("label")?),
            scope: cells.next("scope")?,
            created: cells.next("created")?,
            expires: cells.next("expires")?,
            revoked: cells.next("revoked")?,
            revoked_by: cells.next("revoked_name")?,
            views: cells.next("views")?,
            last_viewed: cells.next("last_viewed")?,
            internet: cells.next("internet")?,
            state: State::MakerNotOwner,
        };
        let owned: bool = cells.next("created_by")?;
        link.state = match link.revoked {
            // no one's name: stopped with its maker. A time of 0 is none, and the link opens no more than any revoked one
            Some(at) if at != 0 => match link.revoked_by {
                Some(_) => State::Revoked,
                None => State::MakerNotOwner,
            },
            _ if link.expires <= now => State::Expired,
            None if owned => State::Active,
            _ => State::MakerNotOwner,
        };
        Ok(link)
    }

    /// The link that token opens at `now`; none where there is none, where it is revoked or expired, or its maker is no
    /// longer an active owner (`share_links.find`). One that opens and can't be read is an error. Where there is none,
    /// and [`profile_of`] has one of that hash, [`stop_unowned`] is to be called for that profile
    pub fn find(of: &Read<'_>, hash: &Secret, now: i64) -> Result<Option<Opened>, StoreError> {
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS}, 1, p.name FROM share_links l JOIN profiles p ON p.id = l.profile_id
                 WHERE l.token_hash = ?1 AND l.revoked IS NULL AND l.expires > ?2 AND {MAKER_OWNS}"
        ))?;
        let mut rows = statement.query(params![hash.expose(), now])?;
        let Some(row) = rows.next()? else {
            return Ok(None);
        };
        let (table, at) = ("profiles", 14);
        Ok(Some(Opened {
            link: read(row, now)?,
            profile_name: Cells { row, table, at }.next("name")?,
        }))
    }

    /// The profile of the link of that token, whether or not it opens: for [`stop_unowned`], and never for an answer
    pub fn profile_of(of: &Read<'_>, hash: &Secret) -> Result<Option<ProfileId>, StoreError> {
        let found = of.db.query_row(
            "SELECT profile_id FROM share_links WHERE token_hash = ?1",
            [hash.expose()],
            |row| row.get(0),
        );
        Ok(found.optional()?.map(ProfileId))
    }

    /// The profile's links, newest first, those that ended too (`share_links.listing`, which calls [`stop_unowned`]
    /// first)
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
        now: i64,
    ) -> Result<Vec<Result<Link, Unsound>>, StoreError> {
        let sql = format!(
            "SELECT {COLUMNS}, {MAKER_OWNS} FROM share_links l WHERE l.profile_id = ?1 ORDER BY l.id DESC"
        );
        each(of, &sql, [profile.0], |row| read(row, now))
    }

    /// The profile's link of that number
    pub fn get(
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
    ) -> Result<Option<Link>, StoreError> {
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS}, {MAKER_OWNS} FROM share_links l WHERE l.id = ?1 AND l.profile_id = ?2"
        ))?;
        let mut rows = statement.query([id, profile.0])?;
        rows.next()?.map(|row| read(row, now)).transpose()
    }

    /// How many of the profile's links open at `now`
    pub fn count_working(of: &Read<'_>, profile: ProfileId, now: i64) -> Result<i64, StoreError> {
        let sql = format!(
            "SELECT COUNT(*) FROM share_links l
                 WHERE l.profile_id = ?1 AND l.revoked IS NULL AND l.expires > ?2 AND {MAKER_OWNS}"
        );
        Ok(of.db.query_row(&sql, [profile.0, now], |row| row.get(0))?)
    }

    /// Makes a link and returns its number; none, and nothing made, where the profile has `most` that open already. Those
    /// that ended long ago go first, by [`prune`]
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        new: &New<'_>,
        most: i64,
    ) -> Result<Option<i64>, StoreError> {
        if count_working(into, profile, new.created)? >= most {
            return Ok(None);
        }
        let label = new.label.filter(|label| !label.is_empty());
        let label = label.map(str::to_owned);
        let row = table::New {
            id: None,
            created_by: Some(new.maker.0),
            created_name: new.maker_name,
            token_hash: new.hash.expose(),
            label: label.as_ref(),
            scope: new.scope,
            created: new.created,
            expires: new.expires,
            revoked: None,
            revoked_name: None,
            views: 0,
            last_viewed: None,
            internet: new.internet,
        };
        table::insert(into, profile, &row).map(Some)
    }

    /// Counts a view of the profile's link; `again`, where a long section of it was asked for in full, notes only when.
    /// Says whether there is such a link
    pub fn viewed(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
        again: bool,
    ) -> Result<bool, StoreError> {
        let noted = into.db()?.execute(
            "UPDATE share_links SET views = views + ?4, last_viewed = ?3 WHERE id = ?1 AND profile_id = ?2",
            params![id, profile.0, now, i64::from(!again)],
        )?;
        Ok(noted > 0)
    }

    /// Ends the profile's link in `name`; none where there is no such link, or it was revoked before
    pub fn revoke(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
        name: &str,
    ) -> Result<Option<Ended>, StoreError> {
        if !table::revoke(into, profile, id, now, Some(name))? {
            return Ok(None);
        }
        let label = into.db()?.query_row(
            "SELECT label FROM share_links WHERE id = ?1",
            [id],
            |row| Ok(Cells::new("share_links", row).next("label")),
        )??;
        Ok(Some(Ended { label: said(label) }))
    }

    /// Revokes for good, in no one's name, every link that would open at `now` were its maker still an active owner: of
    /// one profile, or of all. Returns how many
    pub fn stop_unowned(
        into: &Write<'_>,
        profile: Option<ProfileId>,
        now: i64,
    ) -> Result<usize, StoreError> {
        // said only where it is given, so that a profile's are found by the index
        let whose = profile.map_or("?2 IS NULL", |_| "l.profile_id = ?2");
        let stopped = into.db()?.execute(
            &format!(
                "UPDATE share_links SET revoked = ?1 WHERE id IN (SELECT l.id FROM share_links l
                     WHERE {whose} AND l.revoked IS NULL AND l.expires > ?1 AND NOT {MAKER_OWNS})"
            ),
            params![now, profile.map(|profile| profile.0)],
        )?;
        Ok(stopped)
    }

    /// Removes the profile's links that ended before `before` (`share_links._prune`: 30 days ago, as one is made), and
    /// says how many
    pub fn prune(from: &Write<'_>, profile: ProfileId, before: i64) -> Result<usize, StoreError> {
        Ok(from.db()?.execute(
            "DELETE FROM share_links WHERE profile_id = ?1 AND IFNULL(revoked, expires) < ?2",
            [profile.0, before],
        )?)
    }
}

/// The calendar feeds: one a person has of a profile (`calendar.py`)
pub mod feeds {
    use rusqlite::{OptionalExtension, Row, params};

    use super::{Unsound, each};
    use crate::activity::named;
    use crate::error::StoreError;
    use crate::rows::people::{Secret, calendar_feeds as table, own_feeds};
    use crate::rows::{Cells, ProfileId, UserId};
    use crate::tx::{Read, Write};

    named! {
        /// How much its entries say
        Details {
            Minimal = "minimal",
            Full = "full",
        }
    }

    /// How long after a fetch was noted the next one is, in seconds
    pub const FETCH_NOTE: i64 = 60;

    /// A feed, without its token
    #[derive(Clone, PartialEq, Eq)]
    pub struct Feed {
        pub id: i64,
        pub profile: ProfileId,
        pub user: UserId,
        pub details: Details,
        pub labs: bool,
        pub meds: bool,
        pub tz: Option<String>,
        pub created: i64,
        pub rotated: Option<i64>,
        pub last_fetched: Option<i64>,
        /// It may be fetched through the sharing port
        pub internet: bool,
    }

    /// A feed, and the username of whose it is
    pub struct Theirs {
        pub feed: Feed,
        pub username: String,
    }

    /// A feed that a token opens, and the name of its profile
    pub struct Opened {
        pub feed: Feed,
        pub profile_name: String,
    }

    /// What a feed is made of
    pub struct New<'a> {
        pub hash: &'a Secret,
        pub details: Details,
        pub labs: bool,
        pub meds: bool,
        pub tz: Option<&'a str>,
        pub internet: bool,
        pub created: i64,
    }

    /// What of a feed is to change: what is none stays as it is
    #[derive(Clone, Copy, Default)]
    pub struct Changes<'a> {
        pub details: Option<Details>,
        pub labs: Option<bool>,
        pub meds: Option<bool>,
        /// `Some(None)` takes the time zone away
        pub tz: Option<Option<&'a str>>,
        pub internet: Option<bool>,
    }

    /// Whose a feed was
    #[derive(Clone, PartialEq, Eq)]
    pub struct Whose {
        pub user: UserId,
        pub username: String,
    }

    unsaid!(Feed, Theirs, Opened, New<'_>, Changes<'_>, Whose);

    /// What [`read`] reads, in its order
    const COLUMNS: &str =
        "f.id, f.profile_id, f.user_id, f.details, f.labs, f.meds, f.tz, f.created, f.rotated,
        f.last_fetched, f.internet";

    /// The person of a row of `calendar_feeds` can no longer view its profile
    const NO_ACCESS: &str = "(NOT EXISTS(SELECT 1 FROM memberships m
            WHERE m.user_id = calendar_feeds.user_id AND m.profile_id = calendar_feeds.profile_id)
        OR EXISTS(SELECT 1 FROM users u WHERE u.id = calendar_feeds.user_id AND u.disabled = 1))";

    fn read(row: &Row<'_>) -> Result<Feed, StoreError> {
        let table = "calendar_feeds";
        let mut cells = Cells::new(table, row);
        Ok(Feed {
            id: cells.next("id")?,
            profile: ProfileId(cells.next("profile_id")?),
            user: UserId(cells.next("user_id")?),
            details: Details::named(&cells.next::<String>("details")?).ok_or(StoreError::Body {
                table,
                column: "details",
            })?,
            labs: cells.next::<i64>("labs")? != 0,
            meds: cells.next::<i64>("meds")? != 0,
            tz: cells.next("tz")?,
            created: cells.next("created")?,
            rotated: cells.next("rotated")?,
            last_fetched: cells.next("last_fetched")?,
            internet: cells.next("internet")?,
        })
    }

    /// The column after a feed's, which is another table's
    fn after(
        row: &Row<'_>,
        table: &'static str,
        column: &'static str,
    ) -> Result<String, StoreError> {
        Cells { row, table, at: 11 }.next(column)
    }

    /// The feed that token opens of that profile; none where its person can no longer view the profile
    /// (`calendar.find`). One that opens and can't be read is an error. Where there is none, and [`is_there`] says there
    /// is one of that hash, [`drop_lost`] is to be called for it
    pub fn find(
        of: &Read<'_>,
        profile: ProfileId,
        hash: &Secret,
    ) -> Result<Option<Opened>, StoreError> {
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS}, p.name FROM calendar_feeds f
                 JOIN memberships m ON m.user_id = f.user_id AND m.profile_id = f.profile_id
                 JOIN users u ON u.id = f.user_id AND u.disabled = 0
                 JOIN profiles p ON p.id = f.profile_id
                 WHERE f.token_hash = ?1 AND f.profile_id = ?2"
        ))?;
        let mut rows = statement.query(params![hash.expose(), profile.0])?;
        let Some(row) = rows.next()? else {
            return Ok(None);
        };
        Ok(Some(Opened {
            feed: read(row)?,
            profile_name: after(row, "profiles", "name")?,
        }))
    }

    /// Whether the profile has a feed of that token, whether or not it opens: for [`drop_lost`], and never for an answer
    pub fn is_there(of: &Read<'_>, profile: ProfileId, hash: &Secret) -> Result<bool, StoreError> {
        Ok(of.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM calendar_feeds WHERE token_hash = ?1 AND profile_id = ?2)",
            params![hash.expose(), profile.0],
            |row| row.get(0),
        )?)
    }

    /// Removes the profile's feed of that token if its person can no longer view the profile, and says whether it did
    pub fn drop_lost(
        from: &Write<'_>,
        profile: ProfileId,
        hash: &Secret,
    ) -> Result<bool, StoreError> {
        let dropped = from.db()?.execute(
            &format!(
                "DELETE FROM calendar_feeds WHERE token_hash = ?1 AND profile_id = ?2 AND {NO_ACCESS}"
            ),
            params![hash.expose(), profile.0],
        )?;
        Ok(dropped > 0)
    }

    /// Removes every feed whose person can no longer view its profile, and says how many
    pub fn drop_without_access(from: &Write<'_>) -> Result<usize, StoreError> {
        let sql = format!("DELETE FROM calendar_feeds WHERE {NO_ACCESS}");
        Ok(from.db()?.execute(&sql, [])?)
    }

    /// Removes every feed of the account, of whichever profile, and says how many
    pub fn drop_of(from: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        Ok(from
            .db()?
            .execute("DELETE FROM calendar_feeds WHERE user_id = ?1", [user.0])?)
    }

    /// How many feeds the account has, of whichever profile
    pub fn count_of(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
        Ok(of.db.query_row(
            "SELECT COUNT(*) FROM calendar_feeds WHERE user_id = ?1",
            [user.0],
            |row| row.get(0),
        )?)
    }

    /// The person's own feed of the profile
    pub fn mine(
        of: &Read<'_>,
        profile: ProfileId,
        user: UserId,
    ) -> Result<Option<Feed>, StoreError> {
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS} FROM calendar_feeds f WHERE f.profile_id = ?1 AND f.user_id = ?2"
        ))?;
        let mut rows = statement.query([profile.0, user.0])?;
        rows.next()?.map(read).transpose()
    }

    /// Every feed of the profile, with whose it is, in the order they were made: for its owners
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
    ) -> Result<Vec<Result<Theirs, Unsound>>, StoreError> {
        let sql = format!(
            "SELECT {COLUMNS}, u.username FROM calendar_feeds f JOIN users u ON u.id = f.user_id
                 WHERE f.profile_id = ?1 ORDER BY f.created, f.user_id"
        );
        each(of, &sql, [profile.0], |row| {
            Ok(Theirs {
                feed: read(row)?,
                username: after(row, "users", "username")?,
            })
        })
    }

    /// Whose the profile's feed of that number is
    pub fn owner_of(
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<UserId>, StoreError> {
        let found = of.db.query_row(
            "SELECT user_id FROM calendar_feeds WHERE id = ?1 AND profile_id = ?2",
            [id, profile.0],
            |row| row.get(0),
        );
        Ok(found.optional()?.map(UserId))
    }

    /// Makes the person's feed of the profile and returns its number. `Constraint` where they have one
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        new: &New<'_>,
    ) -> Result<i64, StoreError> {
        let row = table::New {
            id: None,
            user_id: user.0,
            token_hash: new.hash.expose(),
            details: new.details.as_str(),
            labs: i64::from(new.labs),
            tz: new.tz,
            created: new.created,
            rotated: None,
            last_fetched: None,
            meds: i64::from(new.meds),
            internet: new.internet,
        };
        table::insert(into, profile, &row)
    }

    /// Gives the person's feed another token, whose address was never fetched, and says whether they have one
    pub fn rotate(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        hash: &Secret,
        now: i64,
        internet: Option<bool>,
    ) -> Result<bool, StoreError> {
        let mut changes = vec![
            own_feeds::Change::TokenHash(hash.expose()),
            own_feeds::Change::Rotated(Some(now)),
            own_feeds::Change::LastFetched(None),
        ];
        changes.extend(internet.map(own_feeds::Change::Internet));
        own_feeds::change(into, profile, user, &changes)
    }

    /// Changes what is given of the person's feed, and says whether they have one
    pub fn change(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        changes: &Changes<'_>,
    ) -> Result<bool, StoreError> {
        let details = changes.details.map(Details::as_str);
        let changes: Vec<_> = [
            details.map(own_feeds::Change::Details),
            changes.labs.map(|on| own_feeds::Change::Labs(on.into())),
            changes.meds.map(|on| own_feeds::Change::Meds(on.into())),
            changes.tz.map(own_feeds::Change::Tz),
            changes.internet.map(own_feeds::Change::Internet),
        ]
        .into_iter()
        .flatten()
        .collect();
        own_feeds::change(into, profile, user, &changes)
    }

    /// Notes that the feed was fetched, unless that was noted less than [`FETCH_NOTE`] seconds ago; says whether it did
    pub fn fetched(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
    ) -> Result<bool, StoreError> {
        let noted = into.db()?.execute(
            "UPDATE calendar_feeds SET last_fetched = ?3
                 WHERE id = ?1 AND profile_id = ?2 AND ?3 - IFNULL(last_fetched, 0) >= ?4",
            [id, profile.0, now, FETCH_NOTE],
        )?;
        Ok(noted > 0)
    }

    /// Removes the profile's feed of that number, and says whose it was
    pub fn remove(
        from: &Write<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<Whose>, StoreError> {
        let Some(user) = owner_of(from, profile, id)? else {
            return Ok(None);
        };
        let username = from.db()?.query_row(
            "SELECT username FROM users WHERE id = ?1",
            [user.0],
            |row| Ok(Cells::new("users", row).next("username")),
        )??;
        table::delete(from, profile, id)?;
        Ok(Some(Whose { user, username }))
    }

    /// Removes the person's own feed of the profile, and says whether they had one
    pub fn remove_own(
        from: &Write<'_>,
        profile: ProfileId,
        user: UserId,
    ) -> Result<bool, StoreError> {
        own_feeds::remove(from, profile, user)
    }
}
