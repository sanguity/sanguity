//! Who is told of what by notification, and what has been sent
//!
//! - [`topics`]: each person's own address on the notification server. It is a secret: whoever has it reads what is sent
//!   there.
//! - [`optins`]: who asked to be told what of which profile. [`optins::wanting`] and [`optins::wants`] ask for the
//!   person's access in the same statement, so that one who lost it is told nothing.
//! - [`sent`]: each notification once, by its key: waiting, sent, failed or dropped.
//!
//! The server's address and its access token are settings and `meta`'s, not kept here.

use rusqlite::Row;

pub use super::install::job_queue::Unsound;
use super::{Cells, UserId};
use crate::activity::named;
use crate::error::StoreError;

named! {
    /// What a person is told of. `RefillsNamed` is a detail of `Refills`, on only beside it: the message names the
    /// medication
    Kind {
        Results = "results",
        Doses = "doses",
        Refills = "refills",
        RefillsNamed = "refills_named",
    }
}

/// The column that holds a kind: `Body` where it is none of them
fn kind(cells: &mut Cells<'_, '_>, table: &'static str) -> Result<Kind, StoreError> {
    let column = "kind";
    let held: String = cells.next(column)?;
    Kind::named(&held).ok_or(StoreError::Body { table, column })
}

/// The first column, an account's number
fn user(row: &Row<'_>) -> rusqlite::Result<UserId> {
    row.get(0).map(UserId)
}

/// Each person's topic
pub mod topics {
    use pycompat::json::Value;
    use rusqlite::{OptionalExtension, params};
    use zeroize::Zeroizing;

    use super::user;
    use crate::error::StoreError;
    use crate::rows::people::Secret;
    use crate::rows::{Cells, UserId};
    use crate::sealed::{BadBody, Body, Place, Sealed, Style};
    use crate::tx::{Read, Write};

    /// A topic, opened. It has no `Debug`, and is cleared as it is dropped
    pub struct Topic(pub Secret);

    impl Body for Topic {
        const STYLE: Style = Style::Text;

        fn read(v: Value) -> Result<Self, BadBody> {
            match v {
                Value::Str(text) => Ok(Self(Secret::new(&Zeroizing::new(text)))),
                _ => Err(BadBody),
            }
        }

        fn write(&self) -> Value {
            Value::Str(self.0.expose().to_owned())
        }
    }

    /// The person's topic, sealed; none where they have none yet
    pub fn get(of: &Read<'_>, user: UserId) -> Result<Option<Sealed<Topic>>, StoreError> {
        let mut statement = of
            .db
            .prepare("SELECT topic FROM notify_topics WHERE user_id = ?1")?;
        let mut rows = statement.query([user.0])?;
        rows.next()?
            .map(|row| Cells::new("notify_topics", row).next("topic"))
            .transpose()
    }

    /// Whether the person has a topic, whatever it holds
    pub fn is_there(of: &Read<'_>, user: UserId) -> Result<bool, StoreError> {
        Ok(of.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM notify_topics WHERE user_id = ?1)",
            [user.0],
            |row| row.get(0),
        )?)
    }

    /// Gives the person this topic in place of the one they had, if any. `renewed`: when, where it was made new along
    /// with another change and not by the person
    pub fn put(
        into: &Write<'_>,
        user: UserId,
        topic: &Topic,
        now: i64,
        renewed: Option<i64>,
    ) -> Result<(), StoreError> {
        let (table, column) = ("notify_topics", "topic");
        let sealed = Sealed::seal_at(Place { table, column }, into.keys.current(), topic)?;
        into.db()?.execute(
            "INSERT INTO notify_topics(user_id, topic, created, renewed) VALUES(?1, ?2, ?3, ?4)
                 ON CONFLICT(user_id) DO UPDATE
                 SET topic = excluded.topic, created = excluded.created, renewed = excluded.renewed",
            params![user.0, sealed.stored(), now, renewed],
        )?;
        Ok(())
    }

    /// When the person's topic was made new along with another change, where it was and [`seen`] was not called since
    pub fn renewed(of: &Read<'_>, user: UserId) -> Result<Option<i64>, StoreError> {
        let found = of
            .db
            .query_row(
                "SELECT renewed FROM notify_topics WHERE user_id = ?1",
                [user.0],
                |row| Ok(Cells::new("notify_topics", row).next("renewed")),
            )
            .optional()?;
        found.transpose().map(Option::flatten)
    }

    /// Takes that mark off, as the person copies the topic's address or a test reaches it; says whether there was one
    pub fn seen(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        let taken = into.db()?.execute(
            "UPDATE notify_topics SET renewed = NULL WHERE user_id = ?1 AND renewed IS NOT NULL",
            [user.0],
        )?;
        Ok(taken > 0)
    }

    /// Everyone who has a topic, by number: each is given a new one where the server changes
    pub fn people(of: &Read<'_>) -> Result<Vec<UserId>, StoreError> {
        let mut statement = of
            .db
            .prepare("SELECT user_id FROM notify_topics ORDER BY user_id")?;
        let found = statement.query_map([], user)?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// How many people have a topic
    pub fn count(of: &Read<'_>) -> Result<i64, StoreError> {
        Ok(of
            .db
            .query_row("SELECT COUNT(*) FROM notify_topics", [], |row| row.get(0))?)
    }
}

/// What people asked to be told of
pub mod optins {
    use std::collections::BTreeMap;

    use rusqlite::{OptionalExtension, params};

    use super::{Kind, Unsound, user};
    use crate::error::StoreError;
    use crate::rows::sharing::{drop_lost_rows, each, unsaid};
    use crate::rows::{Cells, ProfileId, UserId};
    use crate::tx::{Read, Write};

    /// A person who wants a kind of a profile, and since when
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub struct Wanting {
        pub user: UserId,
        pub since: i64,
    }

    /// A profile a person can see, and what they asked to be told of it
    pub struct Choice {
        pub profile: ProfileId,
        pub name: String,
        kinds: Vec<Kind>,
    }

    impl Choice {
        pub fn has(&self, kind: Kind) -> bool {
            self.kinds.contains(&kind)
        }
    }

    unsaid!(Choice);

    /// What turning a kind on came to
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Turned {
        On,
        /// It was on before
        Already,
        /// The detail of a kind that is off: nothing is changed
        NeedsKind,
    }

    /// Those who asked for the kind `?2` of the profile `?1`, are members of it still and not disabled
    const WANTED: &str = "FROM notify_optins o
        JOIN users u ON u.id = o.user_id WHERE o.profile_id = ?1 AND o.kind = ?2 AND u.disabled = 0
        AND EXISTS(SELECT 1 FROM memberships AS m NOT INDEXED
            WHERE m.user_id = o.user_id AND m.profile_id = o.profile_id)";

    /// The people who want the kind of the profile and can still see it, by number: an [`Unsound`]'s is the person's
    pub fn wanting(
        of: &Read<'_>,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<Vec<Result<Wanting, Unsound>>, StoreError> {
        let sql = format!("SELECT o.user_id, o.created {WANTED} ORDER BY o.user_id");
        each(of, &sql, params![profile.0, kind.as_str()], |row| {
            let mut cells = Cells::new("notify_optins", row);
            Ok(Wanting {
                user: UserId(cells.next("user_id")?),
                since: cells.next("created")?,
            })
        })
    }

    /// The first of them to ask, whose time zone is the profile's where nothing else says one
    pub fn first_wanting(
        of: &Read<'_>,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<Option<UserId>, StoreError> {
        let sql = format!("SELECT o.user_id {WANTED} ORDER BY o.created, o.user_id LIMIT 1");
        let found = of
            .db
            .query_row(&sql, params![profile.0, kind.as_str()], user);
        Ok(found.optional()?)
    }

    /// Whether the person wants the kind of the profile and can still see it
    pub fn wants(
        of: &Read<'_>,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<bool, StoreError> {
        let sql = format!("SELECT EXISTS(SELECT 1 {WANTED} AND o.user_id = ?3)");
        let asked = params![profile.0, kind.as_str(), user.0];
        Ok(of.db.query_row(&sql, asked, |row| row.get(0))?)
    }

    /// The profiles someone asked for the kind of, by number, whether or not they still can see them
    pub fn profiles_with(of: &Read<'_>, kind: Kind) -> Result<Vec<ProfileId>, StoreError> {
        let mut statement = of.db.prepare(
            "SELECT DISTINCT profile_id FROM notify_optins WHERE kind = ?1 ORDER BY profile_id",
        )?;
        let found = statement.query_map([kind.as_str()], |row| row.get(0).map(ProfileId))?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// How many people asked for anything
    pub fn count_people(of: &Read<'_>) -> Result<i64, StoreError> {
        Ok(of.db.query_row(
            "SELECT COUNT(DISTINCT user_id) FROM notify_optins",
            [],
            |row| row.get(0),
        )?)
    }

    /// The kinds the person asked for, by profile: one that can't be read stands for its profile, and one whose profile
    /// can't be read for the profile 0, which there is none of. A name that is none of [`Kind`]'s is no choice of today's
    fn asked(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<BTreeMap<i64, Result<Vec<Kind>, StoreError>>, StoreError> {
        let mut statement = of
            .db
            .prepare("SELECT profile_id, kind FROM notify_optins WHERE user_id = ?1")?;
        let mut rows = statement.query([user.0])?;
        let mut found = BTreeMap::new();
        while let Some(row) = rows.next()? {
            let mut cells = Cells::new("notify_optins", row);
            let profile: i64 = match cells.next("profile_id") {
                Ok(profile) => profile,
                Err(error) => {
                    found.insert(0, Err(error));
                    continue;
                }
            };
            let kinds = found.entry(profile).or_insert_with(|| Ok(Vec::new()));
            match cells.next::<String>("kind") {
                Ok(name) => {
                    if let Ok(kinds) = kinds {
                        kinds.extend(Kind::named(&name));
                    }
                }
                Err(error) => *kinds = Err(error),
            }
        }
        Ok(found)
    }

    /// The profiles the person can see, by name, each with what they asked for (`notify.choices`). An [`Unsound`]'s
    /// number is the profile's; 0, at the end, where what they asked for doesn't say of which
    pub fn choices(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Choice, Unsound>>, StoreError> {
        let mut asked = asked(of, user)?;
        let lost = asked.remove(&0).and_then(Result::err);
        let sql = "SELECT p.id, p.name FROM profiles p
            WHERE p.id IN (SELECT profile_id FROM memberships NOT INDEXED WHERE user_id = ?1)
            ORDER BY p.name COLLATE NOCASE, p.id";
        let mut choices = each(of, sql, [user.0], |row| {
            let mut cells = Cells::new("profiles", row);
            let (profile, name) = (cells.next("id")?, cells.next("name")?);
            let kinds = match asked.get(&profile) {
                Some(Ok(kinds)) => kinds.clone(),
                Some(Err(error)) => return Err(error.clone()),
                None => Vec::new(),
            };
            let profile = ProfileId(profile);
            Ok(Choice {
                profile,
                name,
                kinds,
            })
        })?;
        choices.extend(lost.map(|error| Err(Unsound { id: 0, error })));
        Ok(choices)
    }

    /// Turns the kind on for the person
    pub fn turn_on(
        into: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
        now: i64,
    ) -> Result<Turned, StoreError> {
        if kind == Kind::RefillsNamed && !wants(into, user, profile, Kind::Refills)? {
            return Ok(Turned::NeedsKind);
        }
        let made = into.db()?.execute(
            "INSERT INTO notify_optins(user_id, profile_id, kind, created) VALUES(?1, ?2, ?3, ?4)
                 ON CONFLICT(user_id, profile_id, kind) DO NOTHING",
            params![user.0, profile.0, kind.as_str(), now],
        )?;
        Ok(if made > 0 {
            Turned::On
        } else {
            Turned::Already
        })
    }

    /// Turns the kind off for the person, and its detail with it; says whether either was on
    pub fn turn_off(
        from: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<bool, StoreError> {
        let with_it = (kind == Kind::Refills).then_some(Kind::RefillsNamed.as_str());
        let removed = from.db()?.execute(
            "DELETE FROM notify_optins WHERE user_id = ?1 AND profile_id = ?2 AND kind IN (?3, ?4)",
            params![user.0, profile.0, kind.as_str(), with_it],
        )?;
        Ok(removed > 0)
    }

    /// Removes for good what was asked for by those who have no access, of one profile or of all; says how many
    pub fn drop_without_access(
        from: &Write<'_>,
        profile: Option<ProfileId>,
    ) -> Result<usize, StoreError> {
        drop_lost_rows(from, "notify_optins", profile)
    }
}

/// The notifications themselves, each made once by its key
pub mod sent {
    use rusqlite::{Params, params};

    use super::{Kind, Unsound, kind};
    use crate::error::StoreError;
    use crate::rows::sharing::unsaid;
    use crate::rows::{Cells, ProfileId, UserId};
    use crate::tx::{Read, Write};

    /// The most that one look sends
    const LOOK: usize = 50;

    /// A notification that waits
    pub struct Waiting {
        pub id: i64,
        pub key: String,
        pub user: UserId,
        pub profile: Option<ProfileId>,
        pub kind: Kind,
        /// How often it was tried
        pub tries: i64,
        pub next_at: i64,
        pub created: i64,
    }

    unsaid!(Waiting);

    fn is(of: &Read<'_>, sql: &str, values: impl Params) -> Result<bool, StoreError> {
        let sql = format!("SELECT EXISTS({sql})");
        Ok(of.db.query_row(&sql, values, |row| row.get(0))?)
    }

    /// Changes one row, and says whether there was one to change
    fn one(into: &Write<'_>, sql: &str, values: impl Params) -> Result<bool, StoreError> {
        Ok(into.db()?.execute(sql, values)? > 0)
    }

    /// Makes a notification that is due now, unless there is one of that key, whatever became of it; says whether it did.
    /// [`Kind::RefillsNamed`] is a detail and no notification of its own: `Constraint`
    pub fn make(
        into: &Write<'_>,
        key: &str,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
        now: i64,
    ) -> Result<bool, StoreError> {
        if kind == Kind::RefillsNamed {
            return Err(StoreError::Constraint);
        }
        one(
            into,
            "INSERT INTO notify_sent(key, user_id, profile_id, kind, next_at, created)
                 VALUES(?1, ?2, ?3, ?4, ?5, ?5) ON CONFLICT(key) DO NOTHING",
            params![key, user.0, profile.0, kind.as_str(), now],
        )
    }

    /// Queues again the one of that key that never went: dropped, or failed and made before `today`, when the profile's
    /// day began. One that waits or was sent is left as it is, and so is one whose state is none of these, or that failed
    /// and whose time of making is no number
    pub fn again(into: &Write<'_>, key: &str, now: i64, today: i64) -> Result<bool, StoreError> {
        one(
            into,
            "UPDATE notify_sent SET state = 'queued', tries = 0, next_at = ?2, created = ?2
                 WHERE key = ?1 AND (state = 'dropped' OR (state = 'failed' AND created < ?3))",
            params![key, now, today],
        )
    }

    /// Whether there is one of that key made at `since` or later, or ever, in whatever state. A time of making that is
    /// no number counts as later than any
    pub fn is_made(of: &Read<'_>, key: &str, since: Option<i64>) -> Result<bool, StoreError> {
        is(
            of,
            "SELECT 1 FROM notify_sent WHERE key = ?1 AND (?2 IS NULL OR created >= ?2)",
            params![key, since],
        )
    }

    /// Whether the person has one of the profile's new records made after `since`, waiting or sent. Only a whole number
    /// says when one was made
    pub fn has_recent_results(
        of: &Read<'_>,
        user: UserId,
        profile: ProfileId,
        since: i64,
    ) -> Result<bool, StoreError> {
        is(
            of,
            "SELECT 1 FROM notify_sent WHERE user_id = ?1 AND profile_id = ?2 AND kind = 'results'
                 AND state IN ('queued', 'sent') AND typeof(created) = 'integer' AND created > ?3",
            [user.0, profile.0, since],
        )
    }

    /// The first 50 that are due at `now`, by number. One that can't be read is beside them and counts for none of the
    /// 50, and so is one whose state is none of the four, due or not. A look ends at the 50th good one, so such a one is
    /// said once fewer than 50 good ones stand before it, and then at each look until [`drop`] is called for it
    pub fn due(of: &Read<'_>, now: i64) -> Result<Vec<Result<Waiting, Unsound>>, StoreError> {
        let table = "notify_sent";
        let mut statement = of.db.prepare(
            "SELECT id, state, key, user_id, profile_id, kind, tries, next_at, created FROM notify_sent
                 WHERE (state = 'queued' AND (next_at <= ?1 OR typeof(next_at) <> 'integer'))
                     OR (state IN ('queued', 'sent', 'failed', 'dropped')) IS NOT 1
                 ORDER BY id",
        )?;
        let mut rows = statement.query([now])?;
        let (mut found, mut good) = (Vec::new(), 0);
        while let Some(row) = rows.next()? {
            let mut cells = Cells::new(table, row);
            let id = cells.next("id")?;
            let waiting = (|| {
                let column = "state";
                if cells.next::<String>(column)? != "queued" {
                    return Err(StoreError::Body { table, column });
                }
                Ok(Waiting {
                    id,
                    key: cells.next("key")?,
                    user: UserId(cells.next("user_id")?),
                    profile: cells.next::<Option<i64>>("profile_id")?.map(ProfileId),
                    kind: kind(&mut cells, table)?,
                    tries: cells.next("tries")?,
                    next_at: cells.next("next_at")?,
                    created: cells.next("created")?,
                })
            })();
            good += usize::from(waiting.is_ok());
            found.push(waiting.map_err(|error| Unsound { id, error }));
            if good == LOOK {
                break;
            }
        }
        Ok(found)
    }

    /// Takes one that is due, so that no other look sends it too: its next try is at `until`, by when this one is over.
    /// False where another has it, or it no longer waits; `Constraint` where `until` is not later than its time was.
    ///
    /// Save it in a write of its own before anything is sent, send outside any write, and save [`went`], [`retry`] or
    /// [`failed`] in another: a write held over a send keeps every other write waiting, and one that isn't saved leaves
    /// what was sent waiting to be sent
    pub fn take(into: &Write<'_>, waiting: &Waiting, until: i64) -> Result<bool, StoreError> {
        if until <= waiting.next_at {
            return Err(StoreError::Constraint);
        }
        one(
            into,
            "UPDATE notify_sent SET next_at = ?2 WHERE id = ?1 AND state = 'queued' AND next_at = ?3",
            [waiting.id, until, waiting.next_at],
        )
    }

    /// It is wanted no more: it waits no longer and was not sent. So is one whose state is none of the four
    pub fn drop(into: &Write<'_>, id: i64) -> Result<bool, StoreError> {
        one(
            into,
            "UPDATE notify_sent SET state = 'dropped' WHERE id = ?1 AND (state IN ('sent', 'failed', 'dropped')) IS NOT 1",
            [id],
        )
    }

    /// Drops every one that waits, as where there is no server to send to; says how many
    pub fn drop_all(into: &Write<'_>) -> Result<usize, StoreError> {
        Ok(into.db()?.execute(
            "UPDATE notify_sent SET state = 'dropped' WHERE state = 'queued'",
            [],
        )?)
    }

    /// It went through, whatever another look made of it meanwhile. Saved by itself, after the send (see [`take`])
    pub fn went(into: &Write<'_>, id: i64, now: i64) -> Result<bool, StoreError> {
        one(
            into,
            "UPDATE notify_sent SET state = 'sent', tries = tries + 1, sent = ?2 WHERE id = ?1",
            [id, now],
        )
    }

    /// It did not go through, the `tries`th time: it is tried again at `next_at`
    pub fn retry(into: &Write<'_>, id: i64, tries: i64, next_at: i64) -> Result<bool, StoreError> {
        one(
            into,
            "UPDATE notify_sent SET tries = ?2, next_at = ?3 WHERE id = ?1 AND state = 'queued'",
            [id, tries, next_at],
        )
    }

    /// It did not go through, the `tries`th time, which was the last
    pub fn failed(into: &Write<'_>, id: i64, tries: i64) -> Result<bool, StoreError> {
        one(
            into,
            "UPDATE notify_sent SET state = 'failed', tries = ?2 WHERE id = ?1 AND state = 'queued'",
            [id, tries],
        )
    }

    /// Removes those that wait no more and were made before `before`, or, of [`Kind::Refills`], before `refills` as
    /// well: these are kept for longer, so that none is made twice. Says how many
    pub fn prune(from: &Write<'_>, before: i64, refills: i64) -> Result<usize, StoreError> {
        Ok(from.db()?.execute(
            "DELETE FROM notify_sent
                 WHERE state <> 'queued' AND created < ?1 AND (kind <> 'refills' OR created < ?2)",
            [before, refills],
        )?)
    }
}
