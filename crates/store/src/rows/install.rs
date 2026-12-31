//! The install's own tables, and those of its files and jobs.
//!
//! - A profile's table takes the profile first and a person's (`profile user_id`) that person: no row of another's is
//!   read, changed or removed by its own number.
//! - The tables of the whole install are for an admin's code and the start's: `backup_runs`, `offsite_runs`,
//!   `offsite_copies` and `update_runs` record what the install does, and `smart_clients` its registrations. None has a
//!   column that makes a row a profile's.
//! - The history (`activity`) is declared and not handed on: it is written and read through its door.
//! - `settings` is read and written one owner at a time ([`settings`]), and `meta` through [`crate::meta`].
//! - What 0.4.2 kept for connected sources is read and never written, and what it sealed there is never opened:
//!   [`Unopened`].

use std::marker::PhantomData;

use rusqlite::types::{Value as Given, ValueRef};
use vault::key::DataKey;

use super::{Cell, Stored, private, table};
use crate::error::StoreError;
use crate::sealed::{Body, Kept, KeptAscii, KeptSpacedAscii, Place, Sealed, Style};

/// What a column that is never written takes: nothing outside this file can make one
#[derive(Clone, Copy)]
pub struct Never(());

/// A sealed value that is kept and never opened. A row read says only that there is one: it holds none of its text, has
/// no `open`, and there is no value to write the column with
pub struct Unopened<T>(PhantomData<fn() -> T>);

impl<T> private::Held for Unopened<T> {}
impl<T> private::Held for Option<Unopened<T>> {}

impl<T: Body + 'static> Cell for Unopened<T> {
    type Given<'g> = Never;
}

impl<T: Body + 'static> Stored for Unopened<T> {
    const STYLE: Option<Style> = Some(T::STYLE);

    fn take(_found: ValueRef<'_>, _place: Place) -> Option<Self> {
        Some(Self(PhantomData))
    }

    fn give(_given: Never, _key: &DataKey, place: Place) -> Result<Given, StoreError> {
        let Place { table, column } = place;
        Err(StoreError::Body { table, column })
    }
}

impl<T: Body + 'static> Cell for Option<Unopened<T>> {
    type Given<'g> = Never;
}

impl<T: Body + 'static> Stored for Option<Unopened<T>> {
    const STYLE: Option<Style> = Some(T::STYLE);
    #[cfg(test)]
    const NULLABLE: bool = true;

    fn take(found: ValueRef<'_>, _place: Place) -> Option<Self> {
        Some((found != ValueRef::Null).then_some(Unopened(PhantomData)))
    }

    fn give(_given: Never, _key: &DataKey, place: Place) -> Result<Given, StoreError> {
        let Place { table, column } = place;
        Err(StoreError::Body { table, column })
    }
}

table! {
    TABLES:

    /// Who outside was contacted for a profile, or for the install
    outside_contacts {
        key id: i64 = Option<i64>;
        profile profile_id: Option<i64>;
        cols {
            Purpose purpose: String,
            Host host: Sealed<String>,
            First first: i64,
            Last last: i64,
            Count count: i64,
        }
    }

    /// Each person's own notification topic. The row's number is the person's, so `New::rowid` counts for nothing
    notify_topics {
        key rowid: i64 = Option<i64>;
        profile user_id: i64;
        cols {
            Topic topic: Sealed<String>,
            Created created: i64,
            Renewed renewed: Option<i64>,
        }
    }

    /// What a person asked to be told of, of a profile
    notify_optins {
        key rowid: i64 = Option<i64>;
        profile user_id: i64;
        cols {
            ProfileId profile_id: i64,
            Kind kind: String,
            Created created: i64,
        }
    }

    /// A person's notifications, waiting and sent
    notify_sent {
        key id: i64 = Option<i64>;
        profile user_id: i64;
        cols {
            Key key: String,
            ProfileId profile_id: Option<i64>,
            Kind kind: String,
            State state: String,
            Tries tries: i64,
            NextAt next_at: i64,
            Created created: i64,
            Sent sent: Option<i64>,
        }
    }

    /// The newest import a person has been shown the news of
    news_seen {
        key profile_id: i64 = i64;
        profile user_id: i64;
        cols {
            ImportId import_id: i64,
            At at: i64,
        }
    }

    backup_runs {
        key id: i64 = Option<i64>;
        install;
        cols {
            Kind kind: String,
            Origin origin: String,
            State state: String,
            File file: Option<String>,
            Size size: Option<i64>,
            Stage stage: Option<String>,
            Done done: Option<i64>,
            Total total: Option<i64>,
            Ok ok: Option<i64>,
            Message message: Option<String>,
            Result result: Option<String>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            Started started: Option<i64>,
            Finished finished: Option<i64>,
        }
    }

    offsite_runs {
        key id: i64 = Option<i64>;
        install;
        cols {
            Kind kind: String,
            Origin origin: String,
            State state: String,
            File file: Option<String>,
            Stage stage: Option<String>,
            Done done: Option<i64>,
            Total total: Option<i64>,
            Ok ok: Option<i64>,
            Message message: Option<String>,
            Result result: Option<String>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            Started started: Option<i64>,
            Finished finished: Option<i64>,
        }
    }

    offsite_copies {
        key id: i64 = Option<i64>;
        install;
        cols {
            Target target: String,
            Name name: String,
            Size size: i64,
            Sha256 sha256: String,
            KeyId key_id: String,
            Uploaded uploaded: i64,
            Checked checked: Option<i64>,
            CheckOk check_ok: Option<i64>,
            State state: String,
            Gone gone: Option<i64>,
        }
    }

    update_runs {
        key id: i64 = Option<i64>;
        install;
        cols {
            Run run: String,
            FromVersion from_version: String,
            ToVersion to_version: String,
            State state: String,
            Stage stage: Option<String>,
            Backup backup: Option<String>,
            Message message: Option<String>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            Finished finished: Option<i64>,
        }
    }

    uploads {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Created created: i64,
            CreatedBy created_by: Option<i64>,
            State state: String,
            Files files: i64,
            Bytes bytes: i64,
            Manifest manifest: Option<Sealed<KeptAscii>>,
            PutBack put_back: i64,
        }
    }

    /// The files of an upload still receiving
    upload_files {
        key rowid: i64 = Option<i64>;
        through uploads(upload_id);
        cols {
            UploadId upload_id: i64,
            Name name: String,
            File file: String,
            Path path: Sealed<String>,
            Bytes bytes: i64,
        }
    }

    jobs {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            UploadId upload_id: i64 => uploads,
            CreatedBy created_by: Option<i64>,
            State state: String,
            Stage stage: Option<String>,
            Importer importer: Option<String>,
            Message message: Option<Sealed<String>>,
            Warnings warnings: Option<Sealed<KeptSpacedAscii>>,
            Summary summary: Option<Sealed<KeptSpacedAscii>>,
            ImportId import_id: Option<i64> => imports,
            Created created: i64,
            Started started: Option<i64>,
            Finished finished: Option<i64>,
            ConfirmedBy confirmed_by: Option<i64>,
            Keep keep: Option<String>,
            Labs labs: Option<Sealed<KeptSpacedAscii>>,
            Same same: Option<String>,
            Aside aside: Option<i64> => uploads,
            Units units: Option<Sealed<KeptSpacedAscii>>,
        }
    }

    /// What an undone import was, for the history
    import_undos {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            ImportId import_id: i64,
            At at: i64,
            ById by_id: Option<i64>,
            ByName by_name: String,
            Entry entry: Sealed<KeptAscii>,
        }
    }

    /// What a sync changed, for its undo
    sync_changes {
        key id: i64 = Option<i64>;
        through imports(import_id);
        cols {
            ImportId import_id: i64,
            EventId event_id: Option<i64> => events,
            MetaImport meta_import: Option<i64> => imports,
            Previous previous: Sealed<Kept>,
        }
    }

    /// The attachments a sync left out
    sync_skipped {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            ConnectionId connection_id: i64 => connections,
            RefHash ref_hash: String,
            Detail detail: Sealed<KeptAscii>,
            Found found: i64,
            ImportId import_id: Option<i64> => imports,
        }
    }
}

/// A profile's connected source, as kept for 0.4.x: read, never written
pub mod connections {
    pub use crate::rows::held::connections::{Row, get, of_profile};
}

/// The registrations with sources, kept like [`connections`]
pub mod smart_clients {
    pub use crate::rows::held::smart_clients::{Row, all, get};
}

/// A sign-in at a source that was under way, kept like [`connections`]
pub mod connect_pending {
    pub use crate::rows::held::connect_pending::{Row, get, of_profile};
}

/// The settings, one owner at a time: the install's, a profile's or an account's. Nothing here reads or writes two kinds
/// together, and a row that names both a profile and an account is none of theirs, as 0.4.2's scopes have it
/// (`settings._where`). The values are text: who defines a setting reads it, and says who may change it
pub mod settings {
    use rusqlite::params;

    pub use crate::rows::held::settings::Row;

    use crate::error::StoreError;
    use crate::rows::held::settings as table;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::{Read, Write};

    /// What a setting holds: one of the two columns
    #[derive(Clone, Copy)]
    pub enum Value<'a> {
        /// `value`: for a setting that holds no health information
        Plain(&'a str),
        /// Given in the clear, and sealed into `sealed`
        Sealed(&'a str),
    }

    /// A setting to be saved
    #[derive(Clone, Copy)]
    pub struct Set<'a> {
        pub key: &'a str,
        pub value: Value<'a>,
        pub changed: i64,
        pub changed_by: Option<i64>,
    }

    #[derive(Clone, Copy)]
    enum Owner {
        Install,
        Profile(ProfileId),
        User(UserId),
    }

    impl Owner {
        fn holds(self) -> &'static str {
            match self {
                Self::Install => "?1 IS NULL AND profile_id IS NULL AND user_id IS NULL",
                Self::Profile(_) => "profile_id = ?1 AND user_id IS NULL",
                Self::User(_) => "profile_id IS NULL AND user_id = ?1",
            }
        }

        fn number(self) -> Option<i64> {
            match self {
                Self::Install => None,
                Self::Profile(ProfileId(number)) | Self::User(UserId(number)) => Some(number),
            }
        }

        fn profile(self) -> Option<ProfileId> {
            match self {
                Self::Profile(number) => Some(number),
                _ => None,
            }
        }

        fn user(self) -> Option<i64> {
            match self {
                Self::User(UserId(number)) => Some(number),
                _ => None,
            }
        }
    }

    /// The `id`s of the owner's rows, or of the one of `key`
    fn numbers(of: &Read<'_>, owner: Owner, key: Option<&str>) -> Result<Vec<i64>, StoreError> {
        let sql = format!(
            "SELECT id FROM settings WHERE {} AND (?2 IS NULL OR key = ?2) ORDER BY id",
            owner.holds()
        );
        let mut statement = of.db.prepare(&sql)?;
        let found = statement.query_map(params![owner.number(), key], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// A row that can't be read is an error in its place
    fn rows(of: &Read<'_>, owner: Owner) -> Result<Vec<Result<Row, StoreError>>, StoreError> {
        if let Owner::Profile(profile) = owner {
            let rows = table::of_profile(of, Some(profile))?;
            // one that names an account too is neither's
            let theirs = rows.filter(|row| !matches!(row, Ok(row) if row.user_id.is_some()));
            return Ok(theirs.collect());
        }
        let numbers = numbers(of, owner, None)?.into_iter();
        let rows = numbers.filter_map(|id| table::get(of, None, id).transpose());
        Ok(rows.collect())
    }

    /// The install's own
    pub fn of_install(of: &Read<'_>) -> Result<Vec<Result<Row, StoreError>>, StoreError> {
        rows(of, Owner::Install)
    }

    /// A profile's
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
    ) -> Result<Vec<Result<Row, StoreError>>, StoreError> {
        rows(of, Owner::Profile(profile))
    }

    /// An account's, the same on every profile
    pub fn of_user(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Row, StoreError>>, StoreError> {
        rows(of, Owner::User(user))
    }

    /// Writes the owner's row of that key, or makes it. An update first, and never an upsert: the index of `settings`
    /// takes a profile numbered 0 for the install
    ///
    /// A row that is sealed is not saved again in the clear (`Constraint`): what was health information once is taken to
    /// be so still
    fn set(into: &Write<'_>, owner: Owner, set: &Set<'_>) -> Result<(), StoreError> {
        let (plain, sealed) = match set.value {
            Value::Plain(text) => (Some(text), None),
            Value::Sealed(text) => (None, Some(text.to_owned())),
        };
        if let Some(&id) = numbers(into, owner, Some(set.key))?.first() {
            let kept_sealed: bool = into.db()?.query_row(
                "SELECT sealed IS NOT NULL FROM settings NOT INDEXED WHERE id = ?1",
                [id],
                |row| row.get(0),
            )?;
            if plain.is_some() && kept_sealed {
                return Err(StoreError::Constraint);
            }
            let changes = [
                table::Change::Value(plain),
                table::Change::Sealed(sealed.as_ref()),
                table::Change::Changed(set.changed),
                table::Change::ChangedBy(set.changed_by),
            ];
            table::update(into, owner.profile(), id, &changes)?;
            return Ok(());
        }
        let new = table::New {
            id: None,
            user_id: owner.user(),
            key: set.key,
            value: plain,
            sealed: sealed.as_ref(),
            changed: set.changed,
            changed_by: set.changed_by,
        };
        table::insert(into, owner.profile(), &new)?;
        Ok(())
    }

    pub fn set_install(into: &Write<'_>, new: &Set<'_>) -> Result<(), StoreError> {
        set(into, Owner::Install, new)
    }

    pub fn set_profile(
        into: &Write<'_>,
        profile: ProfileId,
        new: &Set<'_>,
    ) -> Result<(), StoreError> {
        set(into, Owner::Profile(profile), new)
    }

    pub fn set_user(into: &Write<'_>, user: UserId, new: &Set<'_>) -> Result<(), StoreError> {
        set(into, Owner::User(user), new)
    }

    /// Removes the owner's row of that key, and says whether there was one
    fn clear(from: &Write<'_>, owner: Owner, key: &str) -> Result<bool, StoreError> {
        let mut cleared = false;
        for id in numbers(from, owner, Some(key))? {
            cleared |= table::delete(from, owner.profile(), id)?;
        }
        Ok(cleared)
    }

    pub fn clear_install(from: &Write<'_>, key: &str) -> Result<bool, StoreError> {
        clear(from, Owner::Install, key)
    }

    pub fn clear_profile(
        from: &Write<'_>,
        profile: ProfileId,
        key: &str,
    ) -> Result<bool, StoreError> {
        clear(from, Owner::Profile(profile), key)
    }

    pub fn clear_user(from: &Write<'_>, user: UserId, key: &str) -> Result<bool, StoreError> {
        clear(from, Owner::User(user), key)
    }
}

/// One person's own row of `notify_optins`, by its whole key
pub mod own_optins {
    use rusqlite::{OptionalExtension, params};

    use super::notify_optins::{self, Change};
    use crate::error::StoreError;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::Write;

    /// Found by its key in the statement itself, so that no other row of the person's is read: a damaged one stops
    /// nothing but itself
    fn number(
        of: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: &str,
    ) -> Result<Option<i64>, StoreError> {
        let found = of.db.query_row(
            "SELECT rowid FROM notify_optins WHERE user_id = ?1 AND profile_id = ?2 AND kind = ?3",
            params![user.0, profile.0, kind],
            |row| row.get(0),
        );
        Ok(found.optional()?)
    }

    /// Changes the person's row, and says whether they had one
    pub fn change(
        into: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: &str,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        match number(into, user, profile, kind)? {
            Some(rowid) => notify_optins::update(into, user, rowid, changes),
            None => Ok(false),
        }
    }

    /// Removes the person's row, and says whether they had one
    pub fn remove(
        from: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: &str,
    ) -> Result<bool, StoreError> {
        match number(from, user, profile, kind)? {
            Some(rowid) => notify_optins::delete(from, user, rowid),
            None => Ok(false),
        }
    }
}

#[cfg(test)]
#[path = "../../tests/unit/install.rs"]
mod tests;
