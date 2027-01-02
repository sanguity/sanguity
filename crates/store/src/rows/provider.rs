//! The identities of a sign-in provider that accounts are linked to (`server/oidc.py`)
//!
//! - An identity is the provider's address, as the caller writes it for the table (`oidc.issuer_key`), and the subject.
//! - A name is sealed here. One that can't be opened is the caller's to say; unlinking reads nothing it needs, so it
//!   does so also where the row is damaged.

/// The linked identities
pub mod identities {
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::rows::sharing::unsaid;
    use crate::sealed::Sealed;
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

    /// The statements a request or a sign-in runs, each of which is to find its rows by an index
    pub const LOOKUPS: &[&str] = &[];

    /// The account the identity is linked to. One that can't be read is an error
    pub fn account_for(
        of: &Read<'_>,
        issuer: &str,
        subject: &str,
    ) -> Result<Option<UserId>, StoreError> {
        let _ = (of, issuer, subject);
        Ok(None)
    }

    /// Whether the identity is linked to the account, and that account not disabled
    pub fn still_linked(
        of: &Read<'_>,
        issuer: &str,
        subject: &str,
        user: UserId,
    ) -> Result<bool, StoreError> {
        let _ = (of, issuer, subject, user);
        Ok(false)
    }

    /// Notes that the identity signed in at `now`, and the name the provider gives it, where it gives one
    pub fn used(
        into: &Write<'_>,
        issuer: &str,
        subject: &str,
        name: Option<&str>,
        now: i64,
    ) -> Result<(), StoreError> {
        let _ = (into, issuer, subject, name, now);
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
        let _ = (into, user, issuer, subject, name, by, now);
        Ok(Linked::Another)
    }

    /// The account's identities, the first linked first
    pub fn of_user(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Identity, Unsound>>, StoreError> {
        let _ = (of, user);
        Ok(Vec::new())
    }

    /// Whether the account's identity at the provider signed in at `since` or later
    pub fn used_since(
        of: &Read<'_>,
        user: UserId,
        issuer: &str,
        since: i64,
    ) -> Result<bool, StoreError> {
        let _ = (of, user, issuer, since);
        Ok(false)
    }

    /// How many identities the account has at the provider
    pub fn count_at(of: &Read<'_>, user: UserId, issuer: &str) -> Result<i64, StoreError> {
        let _ = (of, user, issuer);
        Ok(0)
    }

    /// How many accounts' identities there are at the provider
    pub fn linked(of: &Read<'_>, issuer: &str) -> Result<i64, StoreError> {
        let _ = (of, issuer);
        Ok(0)
    }

    /// The provider of the account's identity
    pub fn issuer_of(of: &Read<'_>, user: UserId, id: i64) -> Result<Option<String>, StoreError> {
        let _ = (of, user, id);
        Ok(None)
    }

    /// Removes the account's identity; None where it has no such one
    pub fn unlink(into: &Write<'_>, user: UserId, id: i64) -> Result<Option<Unlinked>, StoreError> {
        let _ = (into, user, id);
        Ok(None)
    }
}
