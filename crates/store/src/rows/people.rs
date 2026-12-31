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
    fn as_str(self) -> &'static str {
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

/// What the account may do with the profile; None where it is no member. Takes each number as what it is, where
/// [`memberships::get`] takes the account's as the row's key
pub fn role_of(
    of: &Read<'_>,
    user: UserId,
    profile: ProfileId,
) -> Result<Option<Role>, StoreError> {
    Err(StoreError::Constraint)
}

/// Whether signing in to the account takes a second step: a secret for codes, or a passkey. Neither is read, so one
/// that can't be is there all the same
pub fn has_second_step(of: &Read<'_>, user: UserId) -> Result<bool, StoreError> {
    Err(StoreError::Constraint)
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
        Err(StoreError::Constraint)
    }

    /// Makes an account and returns its number
    pub fn insert(into: &Write<'_>, new: &New<'_>) -> Result<UserId, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Writes the columns named, and says whether there is such an account
    pub fn update(
        into: &Write<'_>,
        user: UserId,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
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
        Err(StoreError::Constraint)
    }

    /// Takes the authenticator away: the secret, the one waiting, the last step and the count of wrong codes. No value
    /// is read, so it does so also where they are damaged; says whether there is such an account. The recovery codes,
    /// the passkeys and the sessions are the caller's to remove (`accounts.turn_off_2fa`)
    pub fn end_second_step(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Counts a code that is about to be checked, and says how many were tried since the last right one, this one among
    /// them. None, with nothing counted, where `most` were made or there is no such account: no code is checked then.
    /// `Body` where the count is no whole number
    pub fn code_try(into: &Write<'_>, user: UserId, most: i64) -> Result<Option<i64>, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Starts the count of wrong codes again, after a recovery code; says whether there is such an account
    pub fn code_right(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Removes the account and every row that is its own, and says whether there was one. What the schema keeps with no
    /// account stays. `Damaged`, with nothing removed, where a row of its own can't be
    pub fn delete(from: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Takes the step of a code as used, if it is later than the last one, and clears the count of wrong codes; says
    /// whether it did. A code is good only where this answers `true`
    pub fn step(into: &Write<'_>, user: UserId, step: i64) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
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

    use crate::error::StoreError;
    use crate::rows::ProfileId;
    use crate::rows::held::profiles as table;
    use crate::rows::purge::{self, Whose};
    use crate::tx::{Read, Write};

    /// The profile
    pub fn get(of: &Read<'_>, profile: ProfileId) -> Result<Option<Row>, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Makes a profile and returns its number
    pub fn insert(into: &Write<'_>, new: &New<'_>) -> Result<ProfileId, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Writes the columns named, and says whether there is such a profile
    pub fn update(
        into: &Write<'_>,
        profile: ProfileId,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Removes the profile, every row that is its own, and its folder once that is saved; says whether there was one.
    /// Where there was none, no folder is touched. `Damaged`, with nothing removed, where a row of its own can't be
    pub fn delete(from: &Write<'_>, profile: ProfileId) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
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
        Err(StoreError::Constraint)
    }
}

/// The share links of a profile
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
        Err(StoreError::Constraint)
    }
}

/// The calendar feeds of a profile, for an owner of it: a member's own feed is changed through [`own_feeds`]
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
        Err(StoreError::Constraint)
    }

    /// Changes the person's feed, and says whether they had one
    pub fn change(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        changes: &[Change<'_>],
    ) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Removes the person's feed, and says whether they had one
    pub fn remove(from: &Write<'_>, profile: ProfileId, user: UserId) -> Result<bool, StoreError> {
        Err(StoreError::Constraint)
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
        Err(StoreError::Constraint)
    }

    /// How many there were after `since`
    pub fn count_since(of: &Read<'_>, since: i64) -> Result<i64, StoreError> {
        Err(StoreError::Constraint)
    }

    /// Drops those before `before`, and says how many
    pub fn prune(from: &Write<'_>, before: i64) -> Result<usize, StoreError> {
        Err(StoreError::Constraint)
    }
}

#[cfg(test)]
#[path = "../../tests/unit/people.rs"]
mod tests;
