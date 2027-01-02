//! The identities of a sign-in provider that accounts are linked to (`server/oidc.py`)
//!
//! - An identity is the provider's address, as the caller writes it for the table (`oidc.issuer_key`), and the subject.
//! - A name is sealed here. One that can't be opened is the caller's to say; unlinking reads nothing it needs, so it
//!   does so also where the row is damaged.

/// The linked identities
pub mod identities {
    use rusqlite::{OptionalExtension, params};

    use crate::error::StoreError;
    use crate::rows::sharing::{each, unsaid};
    use crate::rows::{Cells, Stored, UserId};
    use crate::sealed::{Place, Sealed};
    use crate::tx::{Read, Write};

    pub use crate::rows::sharing::Unsound;

    /// One of an account's identities
    pub struct Identity {
        pub id: i64,
        pub issuer: String,
        pub subject: String,
        pub name: Option<Sealed<String>>,
        pub created: i64,
        pub last_used: Option<i64>,
        /// Who linked it, where that account is still there
        pub by: Option<(UserId, String)>,
    }

    /// One just unlinked, as far as it can be read
    pub struct Unlinked {
        pub subject: Option<String>,
        /// None also where the stored name is empty
        pub name: Option<Sealed<String>>,
    }

    unsaid!(Identity, Unlinked);

    /// What came of linking
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Linked {
        Made(i64),
        /// The identity is linked already, to this account
        Held(UserId),
        /// The account has an identity at this provider already
        Another,
    }

    const ACCOUNT_FOR: &str =
        "SELECT user_id FROM oidc_identities WHERE issuer = ?1 AND subject = ?2";
    const STILL_LINKED: &str =
        "SELECT EXISTS(SELECT 1 FROM oidc_identities AS i JOIN users AS u ON u.id = i.user_id
        WHERE i.issuer = ?1 AND i.subject = ?2 AND i.user_id = ?3 AND u.disabled = 0)";
    const HAS_ONE: &str =
        "SELECT EXISTS(SELECT 1 FROM oidc_identities WHERE issuer = ?1 AND user_id = ?2)";
    const OF_USER: &str =
        "SELECT i.id, i.issuer, i.subject, i.name, i.created, i.last_used, b.id, b.username
        FROM oidc_identities AS i LEFT JOIN users AS b ON b.id = i.linked_by WHERE i.user_id = ?1 ORDER BY i.id";
    const USED_SINCE: &str = "SELECT EXISTS(SELECT 1 FROM oidc_identities
        WHERE user_id = ?1 AND issuer = ?2 AND last_used >= ?3)";
    const COUNT_AT: &str =
        "SELECT COUNT(*) FROM oidc_identities WHERE user_id = ?1 AND issuer = ?2";
    const LINKED_AT: &str = "SELECT COUNT(*) FROM oidc_identities WHERE issuer = ?1";
    const ISSUER_OF: &str = "SELECT issuer FROM oidc_identities WHERE id = ?1 AND user_id = ?2";
    const UNLINK: &str =
        "DELETE FROM oidc_identities WHERE id = ?1 AND user_id = ?2 RETURNING subject, name";

    /// The statements a request or a sign-in runs, each of which is to find its rows by an index
    pub const LOOKUPS: &[&str] = &[
        ACCOUNT_FOR,
        STILL_LINKED,
        HAS_ONE,
        OF_USER,
        USED_SINCE,
        COUNT_AT,
        LINKED_AT,
        ISSUER_OF,
        UNLINK,
    ];

    fn place() -> Place {
        Place {
            table: "oidc_identities",
            column: "name",
        }
    }

    /// The account the identity is linked to. One that can't be read is an error
    pub fn account_for(
        of: &Read<'_>,
        issuer: &str,
        subject: &str,
    ) -> Result<Option<UserId>, StoreError> {
        let mut statement = of.db.prepare_cached(ACCOUNT_FOR)?;
        let mut rows = statement.query([issuer, subject])?;
        match rows.next()? {
            Some(row) => Ok(Some(UserId(
                Cells::new("oidc_identities", row).next("user_id")?,
            ))),
            None => Ok(None),
        }
    }

    /// Whether the identity is linked to the account, and that account not disabled
    pub fn still_linked(
        of: &Read<'_>,
        issuer: &str,
        subject: &str,
        user: UserId,
    ) -> Result<bool, StoreError> {
        let mut statement = of.db.prepare_cached(STILL_LINKED)?;
        Ok(statement.query_row(params![issuer, subject, user.0], |row| row.get(0))?)
    }

    /// `name` as it is stored: none for an empty one
    fn sealed_name(
        into: &Write<'_>,
        name: Option<&str>,
    ) -> Result<rusqlite::types::Value, StoreError> {
        let name = name.filter(|name| !name.is_empty()).map(str::to_owned);
        <Option<Sealed<String>> as Stored>::give(name.as_ref(), into.keys.current(), place())
    }

    /// Notes that the identity signed in at `now`, and the name the provider gives it, where it gives one
    pub fn used(
        into: &Write<'_>,
        issuer: &str,
        subject: &str,
        name: Option<&str>,
        now: i64,
    ) -> Result<(), StoreError> {
        let name = sealed_name(into, name)?;
        into.db()?.execute(
            "UPDATE oidc_identities SET last_used = ?3, name = COALESCE(?4, name) WHERE issuer = ?1 AND subject = ?2",
            params![issuer, subject, now, name],
        )?;
        Ok(())
    }

    /// Links the identity to the account, `by` an admin or no one else
    pub fn link(
        into: &Write<'_>,
        user: UserId,
        issuer: &str,
        subject: &str,
        name: Option<&str>,
        by: Option<UserId>,
        now: i64,
    ) -> Result<Linked, StoreError> {
        if let Some(holder) = account_for(into, issuer, subject)? {
            return Ok(Linked::Held(holder));
        }
        let mut has = into.db.prepare_cached(HAS_ONE)?;
        if has.query_row(params![issuer, user.0], |row| row.get(0))? {
            return Ok(Linked::Another);
        }
        let name = sealed_name(into, name)?;
        let db = into.db()?;
        db.execute(
            "INSERT INTO oidc_identities(issuer, subject, user_id, name, created, linked_by)
             VALUES(?1, ?2, ?3, ?4, ?5, ?6)",
            params![issuer, subject, user.0, name, now, by.map(|by| by.0)],
        )?;
        Ok(Linked::Made(db.last_insert_rowid()))
    }

    /// The account's identities, the first linked first
    pub fn of_user(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Identity, Unsound>>, StoreError> {
        each(of, OF_USER, [user.0], |row| {
            let mut cells = Cells::new("oidc_identities", row);
            let id = cells.next("id")?;
            let issuer = cells.next("issuer")?;
            let subject = cells.next("subject")?;
            let name: Option<Sealed<String>> = cells.next("name")?;
            let created = cells.next("created")?;
            let last_used = cells.next("last_used")?;
            let by: Option<i64> = cells.next("linked_by")?;
            let by_name: Option<String> = cells.next("linked_by")?;
            Ok(Identity {
                id,
                issuer,
                subject,
                name: name.filter(|name| name.stored() != Some("")),
                created,
                last_used,
                by: by.map(UserId).zip(by_name),
            })
        })
    }

    /// Whether the account's identity at the provider signed in at `since` or later
    pub fn used_since(
        of: &Read<'_>,
        user: UserId,
        issuer: &str,
        since: i64,
    ) -> Result<bool, StoreError> {
        let mut statement = of.db.prepare_cached(USED_SINCE)?;
        Ok(statement.query_row(params![user.0, issuer, since], |row| row.get(0))?)
    }

    /// How many identities the account has at the provider
    pub fn count_at(of: &Read<'_>, user: UserId, issuer: &str) -> Result<i64, StoreError> {
        let mut statement = of.db.prepare_cached(COUNT_AT)?;
        Ok(statement.query_row(params![user.0, issuer], |row| row.get(0))?)
    }

    /// How many accounts' identities there are at the provider
    pub fn linked(of: &Read<'_>, issuer: &str) -> Result<i64, StoreError> {
        let mut statement = of.db.prepare_cached(LINKED_AT)?;
        Ok(statement.query_row([issuer], |row| row.get(0))?)
    }

    /// The provider of the account's identity
    pub fn issuer_of(of: &Read<'_>, user: UserId, id: i64) -> Result<Option<String>, StoreError> {
        let mut statement = of.db.prepare_cached(ISSUER_OF)?;
        let mut rows = statement.query([id, user.0])?;
        match rows.next()? {
            Some(row) => Ok(Some(Cells::new("oidc_identities", row).next("issuer")?)),
            None => Ok(None),
        }
    }

    /// Removes the account's identity; None where it has no such one
    pub fn unlink(into: &Write<'_>, user: UserId, id: i64) -> Result<Option<Unlinked>, StoreError> {
        let mut statement = into.db()?.prepare_cached(UNLINK)?;
        let removed = statement.query_row([id, user.0], |row| {
            let name = match row.get_ref(1)? {
                rusqlite::types::ValueRef::Null => None,
                found => {
                    let stored = found.as_str().ok().map(str::to_owned);
                    (stored.as_deref() != Some("")).then(|| Sealed::stored_at(place(), stored))
                }
            };
            let subject = row.get_ref(0)?.as_str().ok().map(str::to_owned);
            Ok(Unlinked { subject, name })
        });
        Ok(removed.optional()?)
    }
}
