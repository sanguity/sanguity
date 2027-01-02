//! Share links and calendar feeds, by their token's hash, with their maker's access
//!
//! - Who may ask is the caller's: an owner for a profile's links, a member for a feed of their own. Whoever holds a
//!   token is let in by [`links::find`] and [`feeds::find`] alone, which ask for the maker's access and the port in the
//!   same statement: one whose maker lost access, was disabled or was removed opens nothing.
//! - A token's hash is given as a [`Secret`](super::people::Secret), and no answer holds one.
//! - What access took with it ends for good, so that giving it back doesn't bring it back: [`links::stop_unowned`],
//!   [`feeds::drop_without_access`] and [`crate::rows::notices::optins::drop_without_access`], after access is taken away
//!   and before it is given (`accounts.end_lost_access`). An account has access where it is a member and its `disabled`
//!   is 0: any other mark is none.

use rusqlite::{Params, Row};

pub use super::install::job_queue::Unsound;
use crate::error::StoreError;
use crate::rows::ProfileId;
use crate::tx::{Read, Write};

/// The port a token was asked on
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Port {
    /// The household's own, where every link and feed is looked for
    Own,
    /// The sharing port, where only what is marked for it is found
    Sharing,
}

/// What a token gives
#[derive(Debug)]
pub enum Found<T> {
    Opens(T),
    /// It would open were its maker, or a feed's person, to have access still: what ends it for good is to be called
    /// for this profile
    Lost(ProfileId),
    None,
}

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

/// How the tables are read for what covers all of a table's rows: by the table itself, so that no index hides one
pub(super) fn scan(profile: Option<ProfileId>) -> &'static str {
    profile.map_or("NOT INDEXED", |_| "")
}

/// The row of `table` that `alias` names has the token `?1` in the table itself: an index can keep the entry of one it
/// had before
fn holds_token(table: &str, alias: &str) -> String {
    format!(
        "EXISTS(SELECT 1 FROM {table} AS t NOT INDEXED WHERE t.id = {alias}.id AND t.token_hash = ?1)"
    )
}

/// The account of a row of `table` is a member of its profile and not switched off. The memberships are read from their
/// table itself: an index can keep the entry of a removed member
fn has_access(table: &str) -> String {
    format!(
        "EXISTS(SELECT 1 FROM memberships AS m NOT INDEXED JOIN users AS u ON u.id = m.user_id
            WHERE m.user_id = {table}.user_id AND m.profile_id = {table}.profile_id AND u.disabled = 0)"
    )
}

/// Removes the rows of `table`, of one profile or of all, whose account has no access, and says how many
pub(super) fn drop_lost_rows(
    from: &Write<'_>,
    table: &str,
    profile: Option<ProfileId>,
) -> Result<usize, StoreError> {
    let scan = scan(profile);
    // said only where it is given, so that a profile's are found by the index
    let whose = profile.map_or("?1 IS NULL", |_| "profile_id = ?1");
    let access = has_access(table);
    let sql = format!("DELETE FROM {table} {scan} WHERE {whose} AND NOT {access}");
    Ok(from
        .db()?
        .execute(&sql, [profile.map(|profile| profile.0)])?)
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
    use rusqlite::{Row, params};

    use super::{Found, Port, Unsound, each, holds_token, scan};
    use crate::activity::named;
    use crate::error::StoreError;
    use crate::rows::access::lowest;
    use crate::rows::people::{Secret, share_links as table};
    use crate::rows::{Cells, ProfileId, UserId};
    use crate::sealed::{Kept, Sealed};
    use crate::tx::{Read, Write};

    const DAY: i64 = 86_400;

    /// How many links of a profile may open at once
    pub const MOST_WORKING: i64 = 20;

    /// The longest a link lasts, in seconds
    pub const LONGEST_LIFE: i64 = 90 * DAY;

    /// How long one that ended stays listed, in seconds
    pub const KEPT_ENDED: i64 = 30 * DAY;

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
        /// The label, opened, or why it can't be: the link is ended either way
        pub label: Result<Option<String>, StoreError>,
    }

    unsaid!(Link, Opened, New<'_>, Ended);

    /// The maker of the link `l` is an active owner of its profile; of two memberships alike, the lower role counts
    fn maker_owns() -> String {
        let role = lowest("l.created_by", "l.profile_id");
        format!(
            "(EXISTS(SELECT 1 FROM users AS u WHERE u.id = l.created_by AND u.disabled = 0) AND {role} >= 3)"
        )
    }

    /// What [`read`] reads, in its order
    const COLUMNS: &str =
        "l.id, l.profile_id, l.created_by, l.created_name, l.label, l.scope, l.created, l.expires,
        l.revoked, l.revoked_name, l.views, l.last_viewed, l.internet";

    /// An empty text is no label, as a NULL is
    fn said(label: Option<Sealed<String>>) -> Option<Sealed<String>> {
        label.filter(|label| label.stored() != Some(""))
    }

    /// The link of a row of [`COLUMNS`] and, after them, [`maker_owns`]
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

    /// The link that token opens at `now` on that port. None where there is none, where it is revoked or expired, and,
    /// on the sharing port, where it isn't marked 1 for it. [`Found::Lost`] where it would open but for its maker, who
    /// is no active owner: [`stop_unowned`] is then to be called for that profile, after which it is none. One that
    /// opens and can't be read is an error (`share_links.find`)
    pub fn find(
        of: &Read<'_>,
        hash: &Secret,
        now: i64,
        port: Port,
    ) -> Result<Found<Opened>, StoreError> {
        let (owns, holds) = (maker_owns(), holds_token("share_links", "l"));
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS}, {owns}, p.name FROM share_links l JOIN profiles p ON p.id = l.profile_id
                 WHERE l.token_hash = ?1 AND l.revoked IS NULL AND l.expires > ?2 AND (?3 OR l.internet IS 1)
                     AND {holds}"
        ))?;
        let mut rows = statement.query(params![hash.expose(), now, port == Port::Own])?;
        let Some(row) = rows.next()? else {
            return Ok(Found::None);
        };
        let (table, at) = ("share_links", 13);
        if !(Cells { row, table, at }).next::<bool>("created_by")? {
            let (table, at) = ("share_links", 1);
            let profile = Cells { row, table, at }.next("profile_id")?;
            return Ok(Found::Lost(ProfileId(profile)));
        }
        let (table, at) = ("profiles", 14);
        Ok(Found::Opens(Opened {
            link: read(row, now)?,
            profile_name: Cells { row, table, at }.next("name")?,
        }))
    }

    /// The profile's links, newest first, those that ended too (`share_links.listing`, which calls [`stop_unowned`]
    /// first)
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
        now: i64,
    ) -> Result<Vec<Result<Link, Unsound>>, StoreError> {
        let owns = maker_owns();
        let sql = format!(
            "SELECT {COLUMNS}, {owns} FROM share_links l WHERE l.profile_id = ?1 ORDER BY l.id DESC"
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
        let owns = maker_owns();
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS}, {owns} FROM share_links l WHERE l.id = ?1 AND l.profile_id = ?2"
        ))?;
        let mut rows = statement.query([id, profile.0])?;
        rows.next()?.map(|row| read(row, now)).transpose()
    }

    /// How many of the profile's links open at `now`
    pub fn count_working(of: &Read<'_>, profile: ProfileId, now: i64) -> Result<i64, StoreError> {
        let owns = maker_owns();
        let sql = format!(
            "SELECT COUNT(*) FROM share_links l
                 WHERE l.profile_id = ?1 AND l.revoked IS NULL AND l.expires > ?2 AND {owns}"
        );
        Ok(of.db.query_row(&sql, [profile.0, now], |row| row.get(0))?)
    }

    /// Makes a link and returns its number; none, and no link made, where the profile has [`MOST_WORKING`] that open
    /// already. One that would last longer than [`LONGEST_LIFE`] is `Constraint`. Those of the profile that ended more
    /// than [`KEPT_ENDED`] ago are removed first: where none is made, that removal stays if the caller saves the write
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        new: &New<'_>,
    ) -> Result<Option<i64>, StoreError> {
        let life = new.expires.checked_sub(new.created);
        if life.is_none_or(|life| life > LONGEST_LIFE) {
            return Err(StoreError::Constraint);
        }
        prune(into, profile, new.created.saturating_sub(KEPT_ENDED))?;
        if count_working(into, profile, new.created)? >= MOST_WORKING {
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
        let held =
            into.db()?
                .query_row("SELECT label FROM share_links WHERE id = ?1", [id], |row| {
                    Ok(Cells::new("share_links", row).next("label"))
                })?;
        let label = held.and_then(|held| match said(held) {
            Some(sealed) => into.open(&sealed).map(Some).map_err(|_| StoreError::Body {
                table: "share_links",
                column: "label",
            }),
            None => Ok(None),
        });
        Ok(Some(Ended { label }))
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
        let scan = scan(profile);
        let owns = maker_owns();
        let stopped = into.db()?.execute(
            &format!(
                "UPDATE share_links AS l {scan} SET revoked = ?1
                     WHERE {whose} AND l.revoked IS NULL AND l.expires > ?1 AND NOT {owns}"
            ),
            params![now, profile.map(|profile| profile.0)],
        )?;
        Ok(stopped)
    }

    /// Removes the profile's links that ended before `before` (`share_links._prune`)
    fn prune(from: &Write<'_>, profile: ProfileId, before: i64) -> Result<(), StoreError> {
        from.db()?.execute(
            "DELETE FROM share_links WHERE profile_id = ?1 AND IFNULL(revoked, expires) < ?2",
            [profile.0, before],
        )?;
        Ok(())
    }
}

/// The calendar feeds: one a person has of a profile (`calendar.py`)
pub mod feeds {
    use rusqlite::{OptionalExtension, Row, params};

    use super::{Found, Port, Unsound, drop_lost_rows, each, has_access, holds_token};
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
        /// Or why it can't be read: the feed is removed either way
        pub username: Result<String, StoreError>,
    }

    unsaid!(Feed, Theirs, Opened, New<'_>, Changes<'_>, Whose);

    /// What [`read`] reads, in its order
    const COLUMNS: &str =
        "f.id, f.profile_id, f.user_id, f.details, f.labs, f.meds, f.tz, f.created, f.rotated,
        f.last_fetched, f.internet";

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

    /// The feed that token opens of that profile on that port; on the sharing port, only one marked 1 for it.
    /// [`Found::Lost`] where it would open but for its person, who can no longer view the profile: [`drop_lost`] is then
    /// to be called for it, after which it is none. One that opens and can't be read is an error (`calendar.find`)
    pub fn find(
        of: &Read<'_>,
        profile: ProfileId,
        hash: &Secret,
        port: Port,
    ) -> Result<Found<Opened>, StoreError> {
        let (access, holds) = (has_access("f"), holds_token("calendar_feeds", "f"));
        let mut statement = of.db.prepare(&format!(
            "SELECT {COLUMNS}, p.name, {access} FROM calendar_feeds f JOIN profiles p ON p.id = f.profile_id
                 WHERE f.token_hash = ?1 AND f.profile_id = ?2 AND (?3 OR f.internet IS 1) AND {holds}"
        ))?;
        let mut rows = statement.query(params![hash.expose(), profile.0, port == Port::Own])?;
        let Some(row) = rows.next()? else {
            return Ok(Found::None);
        };
        let (table, at) = ("calendar_feeds", 12);
        if !(Cells { row, table, at }).next::<bool>("user_id")? {
            return Ok(Found::Lost(profile));
        }
        Ok(Found::Opens(Opened {
            feed: read(row)?,
            profile_name: after(row, "profiles", "name")?,
        }))
    }

    /// Removes the profile's feed of that token if its person can no longer view the profile, and says whether it did
    pub fn drop_lost(
        from: &Write<'_>,
        profile: ProfileId,
        hash: &Secret,
    ) -> Result<bool, StoreError> {
        let access = has_access("calendar_feeds");
        let dropped = from.db()?.execute(
            &format!(
                "DELETE FROM calendar_feeds WHERE token_hash = ?1 AND profile_id = ?2 AND NOT {access}"
            ),
            params![hash.expose(), profile.0],
        )?;
        Ok(dropped > 0)
    }

    /// Removes every feed whose person can no longer view its profile, of one profile or of all, and says how many
    pub fn drop_without_access(
        from: &Write<'_>,
        profile: Option<ProfileId>,
    ) -> Result<usize, StoreError> {
        drop_lost_rows(from, "calendar_feeds", profile)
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
        table::delete(from, profile, id)?;
        let found = from.db()?.query_row(
            "SELECT username FROM users WHERE id = ?1",
            [user.0],
            |row| Ok(Cells::new("users", row).next("username")),
        );
        let missing = StoreError::Body {
            table: "users",
            column: "username",
        };
        let username = found.optional()?.unwrap_or(Err(missing));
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
