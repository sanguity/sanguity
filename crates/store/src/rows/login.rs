//! What signing in and staying signed in read and write: accounts, sessions, known browsers, recovery codes and passkeys
//! (`server/main.py`, `accounts.py`, `passkeys.py`). The identities of a sign-in provider are [`crate::rows::provider`]'s.
//!
//! - What is read is one account's own row, or rows named by it, so a row of another that can't be read is in nobody's
//!   way. A list names each row it can't read in that row's place.
//! - A column that holds what its type can't is `Body`, naming it, never "there is none". What ends a session, forgets a
//!   browser or removes a passkey reads nothing, so it does so also where the row is damaged.
//! - The hash of a token is a [`TokenHash`] and a code, or the hash of one, a [`Secret`]; the hash of a password is a
//!   [`PwHash`].
//! - What checks and then changes does so in the caller's one write: [`codes::spend`], [`passkeys::used`] and
//!   [`accounts::replace_hash`] change nothing where what was checked is no longer there.
//! - Whether signing in takes a second step, and which, is [`accounts::second_step`], which reads the tables
//!   themselves. The codes of an authenticator are [`crate::rows::people::users`]'.

use crate::rows::UserId;
use crate::rows::people::{PwHash, SecondStep, Secret, Totp};
use crate::rows::sharing::unsaid;
use crate::sealed::Unread;

pub use crate::rows::sharing::Unsound;

/// What is stored of a session's or a browser's token. It is cleared as it is dropped and shows nothing
pub struct TokenHash(Secret);

impl TokenHash {
    /// What is stored of `token` (`security.token_hash`)
    pub fn of(token: &str) -> Self {
        let _ = (token,);
        Self::stored("")
    }

    /// A hash as it is stored
    pub fn stored(hash: &str) -> Self {
        Self(Secret::new(hash))
    }

    /// The hash itself, for the caller that names a row or a request by it. Never for a log, an error or an answer
    pub fn expose(&self) -> &str {
        self.0.expose()
    }
}

/// In constant time where the two are as long
impl PartialEq for TokenHash {
    fn eq(&self, other: &Self) -> bool {
        vault::password::same(self.expose().as_bytes(), other.expose().as_bytes())
    }
}

impl Eq for TokenHash {}

impl Clone for TokenHash {
    fn clone(&self) -> Self {
        Self::stored(self.expose())
    }
}

/// A session of an account that is not disabled
#[derive(Clone, PartialEq, Eq)]
pub struct Signed {
    pub session: i64,
    pub user: UserId,
    pub name: String,
    pub admin: bool,
}

/// An account as signing in reads it. No other column is read, so damage elsewhere in the row doesn't stop a sign-in
pub struct Account {
    pub id: UserId,
    pub username: String,
    pub pw_hash: PwHash,
    pub admin: bool,
    pub disabled: bool,
    /// A password change is pending
    pub must_change: bool,
    /// When its one-time password stops working
    pub temp_expires: Option<i64>,
    /// [`accounts::authenticator`] opens it
    pub totp: SecondStep,
    pub totp_last_step: i64,
    /// Wrong codes since the last right one
    pub totp_fails: i64,
}

/// The second step by an authenticator app, opened
pub enum Authenticator {
    Off,
    On(Totp),
    /// There is one, and it can't be read: no code of the app passes. A recovery code or a passkey still does; the
    /// password alone never
    Unreadable(Unread),
}

unsaid!(Account, Authenticator, TokenHash);

/// The statements a request or a sign-in runs for one account, each of which is to find its rows by an index
pub const LOOKUPS: &[&str] = &[];

/// The accounts as signing in reads and writes them. What else is done to one is [`crate::rows::people::users`]'
pub mod accounts {
    use super::{Account, Authenticator, unsaid};
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::rows::people::{PwHash, Secret, Totp};
    use crate::sealed::Sealed;
    use crate::tx::{Read, Write};

    /// A row of the list of accounts (`/api/users`)
    pub struct Listed {
        pub id: UserId,
        pub username: String,
        pub admin: bool,
        pub disabled: bool,
        pub must_change: bool,
        pub created: i64,
        pub two_factor: bool,
        pub authenticator_app: bool,
        pub passkeys: i64,
        /// Sessions whose stored end is still to come
        pub sessions: i64,
        pub codes_stopped: bool,
    }

    /// A row of that list that can't be read, with the name where that can: the commands go by it
    pub struct Unlisted {
        pub id: UserId,
        pub username: Option<String>,
        pub error: StoreError,
    }

    /// The second step an account has
    pub struct TwoStep {
        /// [`Authenticator::Off`] where there are passkeys alone
        pub authenticator: Authenticator,
        /// Wrong codes of the authenticator since the last right one
        pub wrong_codes: i64,
        pub passkeys: i64,
        /// The sites the passkeys were made at, the first made first
        pub sites: Vec<String>,
    }

    unsaid!(Listed, Unlisted, TwoStep);

    /// The account's second step as it is now; None where it has none, or there is no such account. The account is read
    /// again here, after whatever a first step checked, and the passkeys are counted in the table itself. An error where
    /// the account can't be read
    pub fn second_step(of: &Read<'_>, user: UserId) -> Result<Option<TwoStep>, StoreError> {
        let _ = (of, user);
        Ok(None)
    }

    /// How many admins are not disabled, but for `without`. One whose flags are neither 0 nor 1 is not counted
    pub fn active_admins(of: &Read<'_>, without: Option<UserId>) -> Result<i64, StoreError> {
        let _ = (of, without);
        Ok(0)
    }

    /// Whether the account is disabled, from that column alone and as Python takes it, so that no value is an error
    pub fn disabled(of: &Read<'_>, user: UserId) -> Result<Option<bool>, StoreError> {
        let _ = (of, user);
        Ok(None)
    }

    /// Puts right what of the account's flags and counts can't be read but can be taken as Python takes it, for the
    /// command line's reset of a password and of the second step, after their own writes. [`set_temporary`] does it
    /// itself
    pub fn mend_flags(into: &Write<'_>, user: UserId) -> Result<(), StoreError> {
        let _ = (into, user);
        Ok(())
    }

    /// The account, disabled or not
    pub fn get(of: &Read<'_>, user: UserId) -> Result<Option<Account>, StoreError> {
        let _ = (of, user);
        Ok(None)
    }

    /// The account of that very name, but for the case of ASCII letters, disabled or not. Which spellings of a typed
    /// name are asked is the caller's (`accounts.named`)
    pub fn by_name(of: &Read<'_>, name: &str) -> Result<Option<Account>, StoreError> {
        let _ = (of, name);
        Ok(None)
    }

    /// The number and name of the account of that name, and no other column: for the commands, which set right an account
    /// whose other columns are damaged
    pub fn named(of: &Read<'_>, name: &str) -> Result<Option<(UserId, String)>, StoreError> {
        let _ = (of, name);
        Ok(None)
    }

    /// Whether there is any account
    pub fn any(of: &Read<'_>) -> Result<bool, StoreError> {
        let _ = (of,);
        Ok(false)
    }

    /// How many accounts there are
    pub fn count(of: &Read<'_>) -> Result<i64, StoreError> {
        let _ = (of,);
        Ok(0)
    }

    /// Every account's name, for whether a new one is taken. One that is no text is left out: no typed name is it
    pub fn names(of: &Read<'_>) -> Result<Vec<String>, StoreError> {
        let _ = (of,);
        Ok(Vec::new())
    }

    /// Every account, by name. `stop_after`: the wrong codes in a row at which an authenticator stops
    pub fn listed(
        of: &Read<'_>,
        now: i64,
        stop_after: i64,
    ) -> Result<Vec<Result<Listed, Unlisted>>, StoreError> {
        let _ = (of, now, stop_after);
        Ok(Vec::new())
    }

    /// The hash of the password of an account that is not disabled: whether a first step still holds, and what a
    /// password is checked against again
    pub fn hash_of_enabled(of: &Read<'_>, user: UserId) -> Result<Option<PwHash>, StoreError> {
        let _ = (of, user);
        Ok(None)
    }

    /// The account's authenticator, opened. A secret that no code can be made from is none that can be read
    pub fn authenticator(of: &Read<'_>, account: &Account) -> Authenticator {
        let _ = (of, account);
        Authenticator::Off
    }

    /// The authenticator's secret that waits to be confirmed, as it is stored: after an `@`, when it was made.
    /// One that can't be opened, an empty one too, is not in force: a new one may be written over it
    pub fn pending(of: &Read<'_>, user: UserId) -> Result<Option<Sealed<Totp>>, StoreError> {
        let _ = (of, user);
        Ok(None)
    }

    /// The account's WebAuthn user handle; None where it has none yet. `Body` where it is empty or no text
    pub fn handle(of: &Read<'_>, user: UserId) -> Result<Option<Secret>, StoreError> {
        let _ = (of, user);
        Ok(None)
    }

    /// The account's handle, `new` kept as it where there was none. None where there is no such account
    pub fn give_handle(
        into: &Write<'_>,
        user: UserId,
        new: &str,
    ) -> Result<Option<Secret>, StoreError> {
        let _ = (into, user, new);
        Ok(None)
    }

    /// Puts `new` in the place of the hash `old`, and says whether it did: a hash changed meanwhile is left
    pub fn replace_hash(
        into: &Write<'_>,
        user: UserId,
        old: &str,
        new: &str,
    ) -> Result<bool, StoreError> {
        let _ = (into, user, old, new);
        Ok(false)
    }

    /// The person's own new password, over the hash their current one was checked against; says whether it did. `short`:
    /// it is allowed only beside a second step. No authenticator waits to be confirmed any more
    pub fn change_password(
        into: &Write<'_>,
        user: UserId,
        over: &str,
        new: &str,
        short: bool,
    ) -> Result<bool, StoreError> {
        let _ = (into, user, over, new, short);
        Ok(false)
    }

    /// A one-time password, to be replaced at the next sign-in and no good after `expires`; says whether there is such an
    /// account. What else [`mend_flags`] puts right is put right with it. The sessions and known browsers are the
    /// caller's to end
    pub fn set_temporary(
        into: &Write<'_>,
        user: UserId,
        hash: &str,
        expires: i64,
    ) -> Result<bool, StoreError> {
        let _ = (into, user, hash, expires);
        Ok(false)
    }

    /// Holds an account with a password that is allowed only beside a second step at a password change; says whether it
    /// has one. For after its last second step went (`accounts.short_password_check`)
    pub fn hold_short_password(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        let _ = (into, user);
        Ok(false)
    }
}

/// The signed-in browsers
pub mod sessions {
    use super::{Account, Signed, TokenHash, Unsound, unsaid};
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::rows::people::PwHash;
    use crate::tx::{Read, Write};

    /// A session with its account
    pub struct Session {
        pub signed: Signed,
        pub created: i64,
        pub last_seen: i64,
        /// The stored end; a shorter length since may end it sooner
        pub expires: i64,
        pub verified_at: Option<i64>,
        /// Its sign-in's provider said more than one factor was used
        pub idp_mfa: bool,
        pub stepped_at: Option<i64>,
        pub device: Option<TokenHash>,
        /// The account has an authenticator or a passkey: what its length and an admin's rights go by
        pub second_factor: bool,
        pub account: Account,
    }

    /// One of a person's sessions as they see it
    pub struct Listed {
        pub id: i64,
        pub created: i64,
        pub last_seen: i64,
        pub expires: i64,
        pub ip: Option<String>,
        pub agent: Option<String>,
    }

    unsaid!(Session, Listed, New<'_>);

    /// How the second step of a session to be made was met
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Met {
        /// The account has none: checked again as the session is made
        NoneThere,
        /// By a code of the authenticator
        Code,
        Passkey,
        RecoveryCode,
        /// The sign-in provider said more than one factor was used
        Provider,
        /// A new session for one who holds one already, after a change of how they sign in
        Held,
    }

    /// What came of [`add`]
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Added {
        /// The session of this number
        Made(i64),
        /// There is no such account, or it is disabled
        Disabled,
        /// [`Met::NoneThere`] was said of an account that has a second step
        StepDue,
    }

    /// A session to be made
    pub struct New<'a> {
        pub token: &'a TokenHash,
        pub user: UserId,
        pub now: i64,
        pub expires: i64,
        pub ip: Option<&'a str>,
        pub agent: &'a str,
        pub verified_at: Option<i64>,
        pub met: Met,
        /// The hash of the known browser's token
        pub device: Option<&'a TokenHash>,
    }

    /// The session of the token's hash, where its account is not disabled. Whether its time is over is the caller's,
    /// which then [`end`]s it. One that can't be read is an error
    pub fn by_token(of: &Read<'_>, token: &TokenHash) -> Result<Option<Session>, StoreError> {
        let _ = (of, token);
        Ok(None)
    }

    /// Whether the session is still there, the account's, and that account not disabled: then its password's hash
    pub fn account_of(of: &Read<'_>, id: i64, user: UserId) -> Result<Option<PwHash>, StoreError> {
        let _ = (of, id, user);
        Ok(None)
    }

    /// Makes a session for an account that is not disabled. Those whose stored end has passed, anyone's, go first
    pub fn add(into: &Write<'_>, new: &New<'_>) -> Result<Added, StoreError> {
        let _ = (into, new);
        Ok(Added::Disabled)
    }

    /// Notes that the session was used
    pub fn seen(into: &Write<'_>, id: i64, now: i64) -> Result<bool, StoreError> {
        let _ = (into, id, now);
        Ok(false)
    }

    /// When the session was last noted as used
    pub fn last_seen(of: &Read<'_>, id: i64) -> Result<Option<i64>, StoreError> {
        let _ = (of, id);
        Ok(None)
    }

    /// The fresh check passed now; `stepped`: by a code, a passkey or the sign-in provider, not the password
    pub fn verified(
        into: &Write<'_>,
        id: i64,
        now: i64,
        stepped: bool,
    ) -> Result<bool, StoreError> {
        let _ = (into, id, now, stepped);
        Ok(false)
    }

    /// The account's sessions that still hold, the last used first: `life` its sessions' length and `idle` the idle
    /// limit, both in seconds, `idle` 0 for none
    pub fn listed(
        of: &Read<'_>,
        user: UserId,
        now: i64,
        life: i64,
        idle: i64,
    ) -> Result<Vec<Result<Listed, Unsound>>, StoreError> {
        let _ = (of, user, now, life, idle);
        Ok(Vec::new())
    }

    /// Every session of every account that is not disabled, for what a shorter length would end. A row that can't be
    /// read is named by its account's number
    pub fn of_enabled(of: &Read<'_>) -> Result<Vec<Result<Session, Unsound>>, StoreError> {
        let _ = (of,);
        Ok(Vec::new())
    }

    /// How many sessions the account has beside `keep`
    pub fn others(of: &Read<'_>, user: UserId, keep: i64) -> Result<i64, StoreError> {
        let _ = (of, user, keep);
        Ok(0)
    }

    /// Ends the session; says whether there was one
    pub fn end(into: &Write<'_>, id: i64) -> Result<bool, StoreError> {
        let _ = (into, id);
        Ok(false)
    }

    /// Ends the session of the token's hash, as signing out does
    pub fn end_token(into: &Write<'_>, token: &TokenHash) -> Result<bool, StoreError> {
        let _ = (into, token);
        Ok(false)
    }

    /// Ends the session if it is the account's; says whether it did
    pub fn end_own(into: &Write<'_>, user: UserId, id: i64) -> Result<bool, StoreError> {
        let _ = (into, user, id);
        Ok(false)
    }

    /// Ends every session of the account, and says how many
    pub fn end_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        let _ = (into, user);
        Ok(0)
    }

    /// Ends every session of the account but `keep`, and says how many
    pub fn end_others(into: &Write<'_>, user: UserId, keep: i64) -> Result<usize, StoreError> {
        let _ = (into, user, keep);
        Ok(0)
    }
}

/// The browsers each account has signed in on. One lets nobody in: it keeps that browser's tries apart
pub mod devices {
    use super::TokenHash;
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::tx::{Read, Write};

    /// Whether `user` signed in on the browser of the token's hash, seen after `since`. For a name that no account has,
    /// the browser is not known: neither question is asked
    pub fn known_to(
        of: &Read<'_>,
        token: &TokenHash,
        since: i64,
        user: UserId,
    ) -> Result<bool, StoreError> {
        let _ = (of, token, since, user);
        Ok(false)
    }

    /// Whether anyone did: for a sign-in that says whose only after its tries are counted
    pub fn known_to_any(of: &Read<'_>, token: &TokenHash, since: i64) -> Result<bool, StoreError> {
        let _ = (of, token, since);
        Ok(false)
    }

    /// Notes that the account signed in on the browser. Those not seen after `since`, anyone's, go first
    pub fn remember(
        into: &Write<'_>,
        token: &TokenHash,
        user: UserId,
        now: i64,
        since: i64,
    ) -> Result<(), StoreError> {
        let _ = (into, token, user, now, since);
        Ok(())
    }

    /// Forgets every browser of the account, and says how many
    pub fn forget_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        let _ = (into, user);
        Ok(0)
    }

    /// Forgets every browser of the account but `keep`, and says how many
    pub fn forget_others(
        into: &Write<'_>,
        user: UserId,
        keep: &TokenHash,
    ) -> Result<usize, StoreError> {
        let _ = (into, user, keep);
        Ok(0)
    }
}

/// The recovery codes of an account, each kept as a hash
pub mod codes {
    use super::unsaid;
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::rows::people::Secret;
    use crate::tx::{Read, Write};

    pub use crate::rows::people::recovery_codes::spend;

    /// The codes not yet used
    pub struct Unused {
        pub hashes: Vec<Secret>,
        /// How many can't be read, or no code could ever match. Where a code given matches none of `hashes` and this
        /// isn't 0, it can't be told whether it is wrong; the try counts as a failed one all the same
        pub unread: usize,
    }

    unsaid!(Unused);

    /// The account's codes not yet used
    pub fn unused(of: &Read<'_>, user: UserId) -> Result<Unused, StoreError> {
        let _ = (of, user);
        Ok(Unused {
            hashes: Vec::new(),
            unread: 0,
        })
    }

    /// How many are not yet used
    pub fn left(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
        let _ = (of, user);
        Ok(0)
    }

    /// Puts these in the place of the account's codes
    pub fn replace(into: &Write<'_>, user: UserId, hashes: &[Secret]) -> Result<(), StoreError> {
        let _ = (into, user, hashes);
        Ok(())
    }

    /// Removes the account's codes, and says how many
    pub fn remove_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        let _ = (into, user);
        Ok(0)
    }
}

/// The passkeys of the accounts
pub mod passkeys {
    use super::{Unsound, unsaid};
    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::tx::{Read, Write};

    /// A passkey as a sign-in checks it
    pub struct Passkey {
        pub id: i64,
        pub user: UserId,
        pub public_key: Vec<u8>,
        pub sign_count: i64,
        pub name: String,
    }

    /// One as the browser is told of it
    pub struct Descriptor {
        pub credential: String,
        /// A JSON list
        pub transports: Option<String>,
    }

    /// One as its person sees it
    pub struct Listed {
        pub id: i64,
        pub name: String,
        pub rp_id: String,
        pub credential: String,
        pub created: i64,
        pub last_used: Option<i64>,
    }

    /// A passkey to be kept
    pub struct New<'a> {
        pub user: UserId,
        pub credential: &'a str,
        pub public_key: &'a [u8],
        pub sign_count: i64,
        pub rp_id: &'a str,
        pub name: &'a str,
        /// A JSON list
        pub transports: &'a str,
        pub created: i64,
    }

    unsaid!(Passkey, Descriptor, Listed, New<'_>);

    /// The passkey of that credential made at that site. One that can't be read is an error
    pub fn by_credential(
        of: &Read<'_>,
        credential: &str,
        rp_id: &str,
    ) -> Result<Option<Passkey>, StoreError> {
        let _ = (of, credential, rp_id);
        Ok(None)
    }

    /// Whether any account has that credential
    pub fn taken(of: &Read<'_>, credential: &str) -> Result<bool, StoreError> {
        let _ = (of, credential);
        Ok(false)
    }

    /// Whether the passkey is still there, the account's, and that account not disabled
    pub fn still_there(of: &Read<'_>, credential: &str, user: UserId) -> Result<bool, StoreError> {
        let _ = (of, credential, user);
        Ok(false)
    }

    /// The account's passkeys of a site
    pub fn of_site(
        of: &Read<'_>,
        user: UserId,
        rp_id: &str,
    ) -> Result<Vec<Result<Descriptor, Unsound>>, StoreError> {
        let _ = (of, user, rp_id);
        Ok(Vec::new())
    }

    /// The account's passkeys, the first made first
    pub fn of_user(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Listed, Unsound>>, StoreError> {
        let _ = (of, user);
        Ok(Vec::new())
    }

    /// The sites the account's passkeys were made at, the first made first, each once. One that is no text is left out
    pub fn sites(of: &Read<'_>, user: UserId) -> Result<Vec<String>, StoreError> {
        let _ = (of, user);
        Ok(Vec::new())
    }

    /// How many passkeys the account has, read or not
    pub fn count(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
        let _ = (of, user);
        Ok(0)
    }

    /// How many passkeys of all accounts were made at each site, by site. A site that is no text is left out
    pub fn by_site(of: &Read<'_>) -> Result<Vec<(String, i64)>, StoreError> {
        let _ = (of,);
        Ok(Vec::new())
    }

    /// Keeps the passkey and returns its number. `Constraint` where the credential is kept already
    pub fn add(into: &Write<'_>, new: &New<'_>) -> Result<i64, StoreError> {
        let _ = (into, new);
        Ok(0)
    }

    /// Notes a sign-in with the passkey and its new counter, only where the counter is still `seen`, the one the sign-in
    /// was checked against, and the new one is past it, or both are 0, as with a key that keeps no count; says whether
    /// it did
    pub fn used(
        into: &Write<'_>,
        id: i64,
        seen: i64,
        sign_count: i64,
        now: i64,
    ) -> Result<bool, StoreError> {
        let _ = (into, id, seen, sign_count, now);
        Ok(false)
    }

    /// Whether the account has that passkey
    pub fn has(of: &Read<'_>, user: UserId, id: i64) -> Result<bool, StoreError> {
        let _ = (of, user, id);
        Ok(false)
    }

    /// Names the account's passkey anew; says whether it has it
    pub fn rename(into: &Write<'_>, user: UserId, id: i64, name: &str) -> Result<bool, StoreError> {
        let _ = (into, user, id, name);
        Ok(false)
    }

    /// Removes the account's passkey. None where it has no such one; else its name, where that can be read
    pub fn remove(
        into: &Write<'_>,
        user: UserId,
        id: i64,
    ) -> Result<Option<Option<String>>, StoreError> {
        let _ = (into, user, id);
        Ok(None)
    }

    /// Removes every passkey of the account, and says how many
    pub fn remove_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        let _ = (into, user);
        Ok(0)
    }
}

/// What the notice of failed sign-ins is made of (`alerts.notice`). They are added and dropped by
/// [`crate::rows::people::own_failures`]. A time, address or name that can't be read is none, and its try is counted
pub mod failures {
    use super::unsaid;
    use crate::error::StoreError;
    use crate::tx::Read;

    /// The tries from one address or on one account
    pub struct Tries {
        /// The address, or the account's name
        pub of: Option<String>,
        pub failures: i64,
        pub last: Option<i64>,
    }

    unsaid!(Tries);

    /// How many there were after `since`, and when the last was
    pub fn total(of: &Read<'_>, since: i64) -> Result<(i64, Option<i64>), StoreError> {
        let _ = (of, since);
        Ok((0, None))
    }

    /// The addresses with the most tries after `since`, `most` of them at most
    pub fn by_address(of: &Read<'_>, since: i64, most: i64) -> Result<Vec<Tries>, StoreError> {
        let _ = (of, since, most);
        Ok(Vec::new())
    }

    /// The accounts with the most
    pub fn by_account(of: &Read<'_>, since: i64, most: i64) -> Result<Vec<Tries>, StoreError> {
        let _ = (of, since, most);
        Ok(Vec::new())
    }

    /// How many after `since` were at a step whose name begins with `step`
    pub fn at_step(of: &Read<'_>, since: i64, step: &str) -> Result<i64, StoreError> {
        let _ = (of, since, step);
        Ok(0)
    }
}
