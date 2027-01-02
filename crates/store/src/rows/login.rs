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

use rusqlite::Row;
use rusqlite::types::ValueRef;

use crate::error::StoreError;
use crate::rows::people::{PwHash, SecondStep, Secret, Totp, has_second_step};
use crate::rows::sharing::{each, unsaid};
use crate::rows::{Cells, UserId};
use crate::sealed::Unread;
use crate::tx::{Read, Write};

pub use crate::rows::sharing::Unsound;

/// What is stored of a session's or a browser's token. It is cleared as it is dropped and shows nothing
pub struct TokenHash(Secret);

impl TokenHash {
    /// What is stored of `token` (`security.token_hash`)
    pub fn of(token: &str) -> Self {
        Self::stored(&vault::password::token_hash(token))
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

/// The columns [`account`] reads, in its order
macro_rules! account_columns {
    () => {
        "u.id, u.username, u.pw_hash, u.is_admin, u.disabled, u.must_change_pw, u.temp_pw_expires, u.totp_secret, \
         u.totp_last_step, u.totp_fails"
    };
}

/// How many columns that is
const ACCOUNT: usize = 10;

fn account(row: &Row<'_>) -> Result<Account, StoreError> {
    let mut cells = Cells::new("users", row);
    Ok(Account {
        id: UserId(cells.next("id")?),
        username: cells.next("username")?,
        pw_hash: cells.next("pw_hash")?,
        admin: cells.next("is_admin")?,
        disabled: cells.next("disabled")?,
        must_change: cells.next("must_change_pw")?,
        temp_expires: cells.next("temp_pw_expires")?,
        totp: cells.next("totp_secret")?,
        totp_last_step: cells.next("totp_last_step")?,
        totp_fails: cells.next("totp_fails")?,
    })
}

/// What `sql`, which finds one row at most, finds
fn one<T>(
    of: &Read<'_>,
    sql: &str,
    values: impl rusqlite::Params,
    read: impl FnOnce(&Row<'_>) -> Result<T, StoreError>,
) -> Result<Option<T>, StoreError> {
    let mut statement = of.db.prepare_cached(sql)?;
    let mut rows = statement.query(values)?;
    rows.next()?.map(read).transpose()
}

const ACCOUNT_BY_ID: &str = concat!(
    "SELECT ",
    account_columns!(),
    " FROM users AS u WHERE u.id = ?1"
);
const ACCOUNT_BY_NAME: &str = concat!(
    "SELECT ",
    account_columns!(),
    " FROM users AS u WHERE u.username = ?1"
);
/// A column as Python takes it for yes or no: a number that isn't 0, or a text or blob that isn't empty
macro_rules! truth {
    ($column:literal) => {
        concat!(
            "(CASE WHEN typeof(",
            $column,
            ") IN ('integer', 'real') THEN ",
            $column,
            " <> 0 ELSE IFNULL(length(CAST(",
            $column,
            " AS BLOB)), 0) > 0 END)"
        )
    };
}

const DISABLED: &str = concat!("SELECT ", truth!("disabled"), " FROM users WHERE id = ?1");
const ENABLED: &str = "SELECT EXISTS(SELECT 1 FROM users WHERE id = ?1 AND disabled = 0)";
/// What of an account the command line's reset and its turning off of the second step put right: a yes or no that is
/// neither 0 nor 1, as Python takes it; an end of a one-time password that is no number and that nothing goes by; and a
/// count of an authenticator that is not there
const MEND: &str = concat!(
    "UPDATE users SET is_admin = ", truth!("is_admin"),
    ", disabled = ", truth!("disabled"),
    ", must_change_pw = ", truth!("must_change_pw"),
    ", temp_pw_expires = CASE WHEN typeof(temp_pw_expires) IN ('integer', 'real')
            THEN CAST(temp_pw_expires AS INTEGER)
        WHEN length(CAST(temp_pw_expires AS BLOB)) = 0 OR NOT ", truth!("must_change_pw"), " THEN NULL
        ELSE temp_pw_expires END,
    totp_last_step = CASE WHEN typeof(totp_last_step) = 'integer' THEN totp_last_step
        WHEN totp_secret IS NULL OR length(CAST(totp_last_step AS BLOB)) = 0 THEN 0 ELSE totp_last_step END,
    totp_fails = CASE WHEN typeof(totp_fails) = 'integer' THEN totp_fails
        WHEN totp_secret IS NULL OR length(CAST(totp_fails AS BLOB)) = 0 THEN 0 ELSE totp_fails END
    WHERE id = ?1"
);
const ACTIVE_ADMINS: &str = "SELECT COUNT(*) FROM users NOT INDEXED
    WHERE is_admin = 1 AND disabled = 0 AND (?1 IS NULL OR id <> ?1)";
const STEP_PASSKEYS: &str = "SELECT COUNT(*) FROM passkeys NOT INDEXED WHERE user_id = ?1";
const NAMED: &str = "SELECT id, username FROM users WHERE username = ?1";
const HASH_OF_ENABLED: &str = "SELECT pw_hash FROM users WHERE id = ?1 AND disabled = 0";
/// Every session of an account that is not disabled, in the columns [`sessions`] reads
macro_rules! enabled_sessions {
    () => {
        concat!(
            "SELECT ",
            account_columns!(),
            ", s.id, s.created, s.last_seen, s.expires, s.verified_at, s.idp_mfa, s.stepped_at, s.device_hash,
            IFNULL(length(CAST(u.totp_secret AS BLOB)), 0) > 0
                OR EXISTS(SELECT 1 FROM passkeys WHERE user_id = u.id)
            FROM sessions AS s JOIN users AS u ON u.id = s.user_id WHERE u.disabled = 0"
        )
    };
}

const SESSIONS_ENABLED: &str = enabled_sessions!();
const SESSION_BY_TOKEN: &str = concat!(enabled_sessions!(), " AND s.token_hash = ?1");
const SESSION_ACCOUNT: &str =
    "SELECT u.pw_hash FROM sessions AS s JOIN users AS u ON u.id = s.user_id
    WHERE s.id = ?1 AND u.id = ?2 AND u.disabled = 0";
const SESSIONS_OF: &str =
    "SELECT id, created, last_seen, expires, ip, agent FROM sessions WHERE user_id = ?1 AND
    expires > ?2 AND created > ?2 - ?3 AND (?4 = 0 OR last_seen >= ?2 - ?4) ORDER BY last_seen DESC";
const LAST_SEEN: &str = "SELECT last_seen FROM sessions WHERE id = ?1";
const OTHER_SESSIONS: &str = "SELECT COUNT(*) FROM sessions WHERE user_id = ?1 AND id <> ?2";
const END_SESSION: &str = "DELETE FROM sessions WHERE id = ?1";
const END_TOKEN: &str = "DELETE FROM sessions WHERE token_hash = ?1";
const END_OWN: &str = "DELETE FROM sessions WHERE id = ?1 AND user_id = ?2";
const END_ALL: &str = "DELETE FROM sessions WHERE user_id = ?1";
const END_OTHERS: &str = "DELETE FROM sessions WHERE user_id = ?1 AND id <> ?2";
const KNOWN_TO_ANY: &str =
    "SELECT EXISTS(SELECT 1 FROM devices WHERE token_hash = ?1 AND last_seen > ?2)";
const KNOWN_TO: &str = "SELECT EXISTS(SELECT 1 FROM devices WHERE token_hash = ?1 AND last_seen > ?2 AND user_id = ?3)";
const FORGET_DEVICES: &str = "DELETE FROM devices WHERE user_id = ?1";
const FORGET_OTHER_DEVICES: &str = "DELETE FROM devices WHERE user_id = ?1 AND token_hash <> ?2";
const UNUSED_CODES: &str =
    "SELECT code_hash FROM recovery_codes WHERE user_id = ?1 AND used_at IS NULL";
const CODES_LEFT: &str =
    "SELECT COUNT(*) FROM recovery_codes WHERE user_id = ?1 AND used_at IS NULL";
const REMOVE_CODES: &str = "DELETE FROM recovery_codes WHERE user_id = ?1";
const PASSKEY_BY_CREDENTIAL: &str = "SELECT id, user_id, public_key, sign_count, name FROM passkeys
    WHERE credential_id = ?1 AND rp_id = ?2";
const PASSKEY_TAKEN: &str = "SELECT EXISTS(SELECT 1 FROM passkeys WHERE credential_id = ?1)";
const PASSKEY_STILL_THERE: &str =
    "SELECT EXISTS(SELECT 1 FROM passkeys AS k JOIN users AS u ON u.id = k.user_id
    WHERE k.credential_id = ?1 AND k.user_id = ?2 AND u.disabled = 0)";
const PASSKEYS_OF_SITE: &str =
    "SELECT id, credential_id, transports FROM passkeys WHERE user_id = ?1 AND rp_id = ?2";
const PASSKEYS_OF: &str = "SELECT id, name, rp_id, credential_id, created, last_used FROM passkeys
    WHERE user_id = ?1 ORDER BY created";
const SITES: &str = "SELECT rp_id FROM passkeys WHERE user_id = ?1 ORDER BY created";
const COUNT_PASSKEYS: &str = "SELECT COUNT(*) FROM passkeys WHERE user_id = ?1";
const HAS_PASSKEY: &str = "SELECT EXISTS(SELECT 1 FROM passkeys WHERE id = ?1 AND user_id = ?2)";
const REMOVE_PASSKEY: &str = "DELETE FROM passkeys WHERE id = ?1 AND user_id = ?2 RETURNING name";
const REMOVE_PASSKEYS: &str = "DELETE FROM passkeys WHERE user_id = ?1";

/// The statements a request or a sign-in runs for one account, each of which is to find its rows by an index
pub const LOOKUPS: &[&str] = &[
    ACCOUNT_BY_ID,
    ACCOUNT_BY_NAME,
    NAMED,
    HASH_OF_ENABLED,
    SESSION_BY_TOKEN,
    SESSION_ACCOUNT,
    SESSIONS_OF,
    LAST_SEEN,
    OTHER_SESSIONS,
    END_SESSION,
    END_TOKEN,
    END_OWN,
    END_ALL,
    END_OTHERS,
    KNOWN_TO_ANY,
    KNOWN_TO,
    DISABLED,
    ENABLED,
    FORGET_DEVICES,
    FORGET_OTHER_DEVICES,
    UNUSED_CODES,
    CODES_LEFT,
    REMOVE_CODES,
    PASSKEY_BY_CREDENTIAL,
    PASSKEY_TAKEN,
    PASSKEY_STILL_THERE,
    PASSKEYS_OF_SITE,
    PASSKEYS_OF,
    SITES,
    COUNT_PASSKEYS,
    HAS_PASSKEY,
    REMOVE_PASSKEY,
    REMOVE_PASSKEYS,
];

/// A yes or no that a statement of `SELECT EXISTS` answers
fn exists(of: &Read<'_>, sql: &str, values: impl rusqlite::Params) -> Result<bool, StoreError> {
    let mut statement = of.db.prepare_cached(sql)?;
    Ok(statement.query_row(values, |row| row.get(0))?)
}

/// A count that a statement answers
fn counted(of: &Read<'_>, sql: &str, values: impl rusqlite::Params) -> Result<i64, StoreError> {
    let mut statement = of.db.prepare_cached(sql)?;
    Ok(statement.query_row(values, |row| row.get(0))?)
}

/// Runs a statement and says how many rows it changed
fn run(into: &Write<'_>, sql: &str, values: impl rusqlite::Params) -> Result<usize, StoreError> {
    let mut statement = into.db()?.prepare_cached(sql)?;
    Ok(statement.execute(values)?)
}

/// The accounts as signing in reads and writes them. What else is done to one is [`crate::rows::people::users`]'
pub mod accounts {
    use rusqlite::params;
    use zeroize::Zeroizing;

    use super::{
        ACCOUNT_BY_ID, ACCOUNT_BY_NAME, ACTIVE_ADMINS, Account, Authenticator, DISABLED,
        HASH_OF_ENABLED, MEND, NAMED, STEP_PASSKEYS, account, counted, exists, one, passkeys, run,
        unsaid,
    };
    use crate::error::StoreError;
    use crate::rows::people::{PwHash, SecondStep, Secret, Totp};
    use crate::rows::{Cells, UserId};
    use crate::sealed::{Sealed, Unread};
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
        let Some(account) = get(of, user)? else {
            return Ok(None);
        };
        let keys = counted(of, STEP_PASSKEYS, [user.0])?;
        let authenticator = authenticator(of, &account);
        if keys == 0 && matches!(authenticator, Authenticator::Off) {
            return Ok(None);
        }
        Ok(Some(TwoStep {
            authenticator,
            wrong_codes: account.totp_fails,
            passkeys: keys,
            sites: passkeys::sites(of, user)?,
        }))
    }

    /// How many admins are not disabled, but for `without`. One whose flags are neither 0 nor 1 is not counted
    pub fn active_admins(of: &Read<'_>, without: Option<UserId>) -> Result<i64, StoreError> {
        counted(of, ACTIVE_ADMINS, [without.map(|user| user.0)])
    }

    /// Whether the account is disabled, from that column alone and as Python takes it, so that no value is an error
    pub fn disabled(of: &Read<'_>, user: UserId) -> Result<Option<bool>, StoreError> {
        one(of, DISABLED, [user.0], |row| Ok(row.get(0)?))
    }

    /// Puts right what of the account's flags and counts can't be read but can be taken as Python takes it, for the
    /// command line's reset of a password and of the second step, after their own writes. [`set_temporary`] does it
    /// itself
    pub fn mend_flags(into: &Write<'_>, user: UserId) -> Result<(), StoreError> {
        run(into, MEND, [user.0])?;
        Ok(())
    }

    /// The account, disabled or not
    pub fn get(of: &Read<'_>, user: UserId) -> Result<Option<Account>, StoreError> {
        one(of, ACCOUNT_BY_ID, [user.0], account)
    }

    /// The account of that very name, but for the case of ASCII letters, disabled or not. Which spellings of a typed
    /// name are asked is the caller's (`accounts.named`)
    pub fn by_name(of: &Read<'_>, name: &str) -> Result<Option<Account>, StoreError> {
        one(of, ACCOUNT_BY_NAME, [name], account)
    }

    /// The number and name of the account of that name, and no other column: for the commands, which set right an account
    /// whose other columns are damaged
    pub fn named(of: &Read<'_>, name: &str) -> Result<Option<(UserId, String)>, StoreError> {
        one(of, NAMED, [name], |row| {
            let mut cells = Cells::new("users", row);
            Ok((UserId(cells.next("id")?), cells.next("username")?))
        })
    }

    /// Whether there is any account
    pub fn any(of: &Read<'_>) -> Result<bool, StoreError> {
        exists(of, "SELECT EXISTS(SELECT 1 FROM users)", [])
    }

    /// How many accounts there are
    pub fn count(of: &Read<'_>) -> Result<i64, StoreError> {
        counted(of, "SELECT COUNT(*) FROM users", [])
    }

    /// Every account's name, for whether a new one is taken. One that is no text is left out: no typed name is it
    pub fn names(of: &Read<'_>) -> Result<Vec<String>, StoreError> {
        let mut statement = of.db.prepare("SELECT username FROM users")?;
        let mut rows = statement.query([])?;
        let mut names = Vec::new();
        while let Some(row) = rows.next()? {
            if let Ok(name) = row.get_ref(0)?.as_str() {
                names.push(name.to_owned());
            }
        }
        Ok(names)
    }

    /// Every account, by name. `stop_after`: the wrong codes in a row at which an authenticator stops
    pub fn listed(
        of: &Read<'_>,
        now: i64,
        stop_after: i64,
    ) -> Result<Vec<Result<Listed, Unlisted>>, StoreError> {
        let mut statement = of.db.prepare(
            "SELECT id, username, is_admin, disabled, must_change_pw, created,
                totp_secret IS NOT NULL OR EXISTS(SELECT 1 FROM passkeys k WHERE k.user_id = users.id),
                totp_secret IS NOT NULL, (SELECT COUNT(*) FROM passkeys k WHERE k.user_id = users.id),
                (SELECT COUNT(*) FROM sessions x WHERE x.user_id = users.id AND x.expires > ?1),
                totp_secret IS NOT NULL AND totp_fails >= ?2
            FROM users ORDER BY username COLLATE NOCASE",
        )?;
        let mut rows = statement.query([now, stop_after])?;
        let mut found = Vec::new();
        while let Some(row) = rows.next()? {
            let id = UserId(row.get(0)?);
            let read = || {
                let mut cells = Cells::new("users", row);
                Ok(Listed {
                    id: UserId(cells.next("id")?),
                    username: cells.next("username")?,
                    admin: cells.next("is_admin")?,
                    disabled: cells.next("disabled")?,
                    must_change: cells.next("must_change_pw")?,
                    created: cells.next("created")?,
                    two_factor: cells.next("two_factor")?,
                    authenticator_app: cells.next("totp_secret")?,
                    passkeys: cells.next("passkeys")?,
                    sessions: cells.next("sessions")?,
                    codes_stopped: cells.next("totp_fails")?,
                })
            };
            let name = row.get_ref(1)?.as_str().ok(); // weakened: a name that is no text is listed as none, beside its error
            found.push(read().map_err(|error| Unlisted {
                id,
                username: name.map(str::to_owned),
                error,
            }));
        }
        Ok(found)
    }

    /// The hash of the password of an account that is not disabled: whether a first step still holds, and what a
    /// password is checked against again
    pub fn hash_of_enabled(of: &Read<'_>, user: UserId) -> Result<Option<PwHash>, StoreError> {
        one(of, HASH_OF_ENABLED, [user.0], |row| {
            Cells::new("users", row).next("pw_hash")
        })
    }

    /// The account's authenticator, opened. A secret that no code can be made from is none that can be read
    pub fn authenticator(of: &Read<'_>, account: &Account) -> Authenticator {
        let SecondStep::On(sealed) = &account.totp else {
            return Authenticator::Off;
        };
        match of.open(sealed) {
            Ok(totp) if is_key(totp.0.expose()) => Authenticator::On(totp),
            Ok(_) => Authenticator::Unreadable(Unread::NotAsWritten),
            Err(why) => Authenticator::Unreadable(why),
        }
    }

    /// Whether codes can be made from the secret: base32 with its padding left off, as `twofactor._code` reads it
    fn is_key(secret: &str) -> bool {
        let padding = "=".repeat(secret.len().wrapping_neg() % 8);
        let padded = Zeroizing::new(secret.to_owned() + &padding);
        let key = vault::base::decode32(padded.as_bytes()).map(Zeroizing::new);
        key.is_some_and(|key| !key.is_empty())
    }

    /// The authenticator's secret that waits to be confirmed, as it is stored: after an `@`, when it was made.
    /// One that can't be opened, an empty one too, is not in force: a new one may be written over it
    pub fn pending(of: &Read<'_>, user: UserId) -> Result<Option<Sealed<Totp>>, StoreError> {
        let sql = "SELECT totp_pending FROM users WHERE id = ?1";
        let found = one(of, sql, [user.0], |row| {
            Cells::new("users", row).next::<Option<Sealed<Totp>>>("totp_pending")
        })?;
        Ok(found.flatten())
    }

    /// The account's WebAuthn user handle; None where it has none yet. `Body` where it is empty or no text
    pub fn handle(of: &Read<'_>, user: UserId) -> Result<Option<Secret>, StoreError> {
        let sql = "SELECT webauthn_handle FROM users WHERE id = ?1";
        let found = one(of, sql, [user.0], |row| {
            Cells::new("users", row).next::<Option<Secret>>("webauthn_handle")
        })?;
        match found.flatten() {
            Some(handle) if handle.expose().is_empty() => Err(StoreError::Body {
                table: "users",
                column: "webauthn_handle",
            }),
            handle => Ok(handle),
        }
    }

    /// The account's handle, `new` kept as it where there was none. None where there is no such account
    pub fn give_handle(
        into: &Write<'_>,
        user: UserId,
        new: &str,
    ) -> Result<Option<Secret>, StoreError> {
        let sql = "UPDATE users SET webauthn_handle = ?2 WHERE id = ?1 AND webauthn_handle IS NULL";
        run(into, sql, params![user.0, new])?;
        handle(into, user)
    }

    /// Puts `new` in the place of the hash `old`, and says whether it did: a hash changed meanwhile is left
    pub fn replace_hash(
        into: &Write<'_>,
        user: UserId,
        old: &str,
        new: &str,
    ) -> Result<bool, StoreError> {
        let sql = "UPDATE users SET pw_hash = ?3 WHERE id = ?1 AND pw_hash = ?2";
        Ok(run(into, sql, params![user.0, old, new])? > 0)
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
        let sql =
            "UPDATE users SET pw_hash = ?3, must_change_pw = 0, temp_pw_expires = NULL, pw_short = ?4,
                totp_pending = NULL WHERE id = ?1 AND pw_hash IS ?2";
        Ok(run(into, sql, params![user.0, over, new, i64::from(short)])? > 0)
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
        let sql = "UPDATE users SET pw_hash = ?2, must_change_pw = 1, temp_pw_expires = ?3, totp_pending = NULL
             WHERE id = ?1";
        let set = run(into, sql, params![user.0, hash, expires])? > 0;
        mend_flags(into, user)?;
        Ok(set)
    }

    /// Holds an account with a password that is allowed only beside a second step at a password change; says whether it
    /// has one. For after its last second step went (`accounts.short_password_check`)
    pub fn hold_short_password(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        let sql = "UPDATE users SET must_change_pw = 1 WHERE id = ?1 AND pw_short = 1";
        Ok(run(into, sql, [user.0])? > 0)
    }
}

/// The signed-in browsers
pub mod sessions {
    use rusqlite::{Row, params};

    use super::{
        ACCOUNT, Account, ENABLED, END_ALL, END_OTHERS, END_OWN, END_SESSION, END_TOKEN, LAST_SEEN,
        OTHER_SESSIONS, SESSION_ACCOUNT, SESSION_BY_TOKEN, SESSIONS_ENABLED, SESSIONS_OF, Signed,
        TokenHash, Unsound, account, counted, each, exists, has_second_step, one, run, unsaid,
    };
    use crate::error::StoreError;
    use crate::rows::people::{PwHash, Secret};
    use crate::rows::{Cells, UserId};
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

    /// The account's columns, then the session's and whether there is a second factor
    fn session(row: &Row<'_>) -> Result<Session, StoreError> {
        let account = account(row)?;
        let mut cells = Cells::new("sessions", row);
        cells.at = ACCOUNT;
        Ok(Session {
            signed: Signed {
                session: cells.next("id")?,
                user: account.id,
                name: account.username.clone(),
                admin: account.admin,
            },
            created: cells.next("created")?,
            last_seen: cells.next("last_seen")?,
            expires: cells.next("expires")?,
            verified_at: cells.next("verified_at")?,
            idp_mfa: cells.next("idp_mfa")?,
            stepped_at: cells.next("stepped_at")?,
            device: cells.next::<Option<Secret>>("device_hash")?.map(TokenHash),
            second_factor: cells.next("user_id")?,
            account,
        })
    }

    /// The session of the token's hash, where its account is not disabled. Whether its time is over is the caller's,
    /// which then [`end`]s it. One that can't be read is an error
    pub fn by_token(of: &Read<'_>, token: &TokenHash) -> Result<Option<Session>, StoreError> {
        one(of, SESSION_BY_TOKEN, [token.expose()], session)
    }

    /// Whether the session is still there, the account's, and that account not disabled: then its password's hash
    pub fn account_of(of: &Read<'_>, id: i64, user: UserId) -> Result<Option<PwHash>, StoreError> {
        one(of, SESSION_ACCOUNT, [id, user.0], |row| {
            Cells::new("users", row).next("pw_hash")
        })
    }

    /// Makes a session for an account that is not disabled. Those whose stored end has passed, anyone's, go first
    pub fn add(into: &Write<'_>, new: &New<'_>) -> Result<Added, StoreError> {
        run(into, "DELETE FROM sessions WHERE expires <= ?1", [new.now])?;
        if !exists(into, ENABLED, [new.user.0])? {
            return Ok(Added::Disabled);
        }
        if new.met == Met::NoneThere && has_second_step(into, new.user)? {
            return Ok(Added::StepDue);
        }
        run(
            into,
            "INSERT INTO sessions(token_hash, user_id, created, last_seen, expires, ip, agent, verified_at, idp_mfa,
                device_hash) VALUES(?1, ?2, ?3, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                new.token.expose(),
                new.user.0,
                new.now,
                new.expires,
                new.ip,
                new.agent,
                new.verified_at,
                i64::from(new.met == Met::Provider),
                new.device.map(TokenHash::expose),
            ],
        )?;
        Ok(Added::Made(into.db()?.last_insert_rowid()))
    }

    /// Notes that the session was used
    pub fn seen(into: &Write<'_>, id: i64, now: i64) -> Result<bool, StoreError> {
        let sql = "UPDATE sessions SET last_seen = ?2 WHERE id = ?1";
        Ok(run(into, sql, [id, now])? > 0)
    }

    /// When the session was last noted as used
    pub fn last_seen(of: &Read<'_>, id: i64) -> Result<Option<i64>, StoreError> {
        one(of, LAST_SEEN, [id], |row| {
            Cells::new("sessions", row).next("last_seen")
        })
    }

    /// The fresh check passed now; `stepped`: by a code, a passkey or the sign-in provider, not the password
    pub fn verified(
        into: &Write<'_>,
        id: i64,
        now: i64,
        stepped: bool,
    ) -> Result<bool, StoreError> {
        let sql = "UPDATE sessions SET verified_at = ?2, stepped_at = CASE WHEN ?3 THEN ?2 ELSE stepped_at END
             WHERE id = ?1";
        Ok(run(into, sql, params![id, now, stepped])? > 0)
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
        each(of, SESSIONS_OF, [user.0, now, life, idle], |row| {
            let mut cells = Cells::new("sessions", row);
            Ok(Listed {
                id: cells.next("id")?,
                created: cells.next("created")?,
                last_seen: cells.next("last_seen")?,
                expires: cells.next("expires")?,
                ip: cells.next("ip")?,
                agent: cells.next("agent")?,
            })
        })
    }

    /// Every session of every account that is not disabled, for what a shorter length would end. A row that can't be
    /// read is named by its account's number
    pub fn of_enabled(of: &Read<'_>) -> Result<Vec<Result<Session, Unsound>>, StoreError> {
        each(of, SESSIONS_ENABLED, [], session)
    }

    /// How many sessions the account has beside `keep`
    pub fn others(of: &Read<'_>, user: UserId, keep: i64) -> Result<i64, StoreError> {
        counted(of, OTHER_SESSIONS, [user.0, keep])
    }

    /// Ends the session; says whether there was one
    pub fn end(into: &Write<'_>, id: i64) -> Result<bool, StoreError> {
        Ok(run(into, END_SESSION, [id])? > 0)
    }

    /// Ends the session of the token's hash, as signing out does
    pub fn end_token(into: &Write<'_>, token: &TokenHash) -> Result<bool, StoreError> {
        Ok(run(into, END_TOKEN, [token.expose()])? > 0)
    }

    /// Ends the session if it is the account's; says whether it did
    pub fn end_own(into: &Write<'_>, user: UserId, id: i64) -> Result<bool, StoreError> {
        Ok(run(into, END_OWN, [id, user.0])? > 0)
    }

    /// Ends every session of the account, and says how many
    pub fn end_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        run(into, END_ALL, [user.0])
    }

    /// Ends every session of the account but `keep`, and says how many
    pub fn end_others(into: &Write<'_>, user: UserId, keep: i64) -> Result<usize, StoreError> {
        run(into, END_OTHERS, [user.0, keep])
    }
}

/// The browsers each account has signed in on. One lets nobody in: it keeps that browser's tries apart
pub mod devices {
    use rusqlite::params;

    use super::{
        FORGET_DEVICES, FORGET_OTHER_DEVICES, KNOWN_TO, KNOWN_TO_ANY, TokenHash, exists, run,
    };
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
        exists(of, KNOWN_TO, params![token.expose(), since, user.0])
    }

    /// Whether anyone did: for a sign-in that says whose only after its tries are counted
    pub fn known_to_any(of: &Read<'_>, token: &TokenHash, since: i64) -> Result<bool, StoreError> {
        exists(of, KNOWN_TO_ANY, params![token.expose(), since])
    }

    /// Notes that the account signed in on the browser. Those not seen after `since`, anyone's, go first
    pub fn remember(
        into: &Write<'_>,
        token: &TokenHash,
        user: UserId,
        now: i64,
        since: i64,
    ) -> Result<(), StoreError> {
        run(into, "DELETE FROM devices WHERE last_seen <= ?1", [since])?;
        let sql =
            "INSERT INTO devices(token_hash, user_id, created, last_seen) VALUES(?1, ?2, ?3, ?3)
             ON CONFLICT(token_hash, user_id) DO UPDATE SET last_seen = excluded.last_seen";
        run(into, sql, params![token.expose(), user.0, now])?;
        Ok(())
    }

    /// Forgets every browser of the account, and says how many
    pub fn forget_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        run(into, FORGET_DEVICES, [user.0])
    }

    /// Forgets every browser of the account but `keep`, and says how many
    pub fn forget_others(
        into: &Write<'_>,
        user: UserId,
        keep: &TokenHash,
    ) -> Result<usize, StoreError> {
        run(into, FORGET_OTHER_DEVICES, params![user.0, keep.expose()])
    }
}

/// The recovery codes of an account, each kept as a hash
pub mod codes {
    use rusqlite::params;

    use super::{CODES_LEFT, REMOVE_CODES, UNUSED_CODES, ValueRef, counted, run, unsaid};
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

    /// Whether some code could match it (`twofactor.recovery_matches`): `h1:`, a salt in hex, with ASCII spaces allowed
    /// between its bytes, and a SHA-256 in small hex; or that hash alone, from before the pepper
    fn is_code_hash(stored: &str) -> bool {
        let sha = |hex: &str| {
            hex.len() == 64 && hex.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        };
        let Some(salted) = stored.strip_prefix("h1:") else {
            return sha(stored);
        };
        let Some((salt, mac)) = salted.split_once(':') else {
            return false;
        };
        let even =
            |run: &str| run.len().is_multiple_of(2) && run.bytes().all(|b| b.is_ascii_hexdigit());
        salt.split(['\t', '\n', '\u{b}', '\u{c}', '\r', ' '])
            .all(even)
            && sha(mac)
    }

    /// The account's codes not yet used
    pub fn unused(of: &Read<'_>, user: UserId) -> Result<Unused, StoreError> {
        let mut statement = of.db.prepare_cached(UNUSED_CODES)?;
        let mut rows = statement.query([user.0])?;
        let (mut hashes, mut unread) = (Vec::new(), 0);
        while let Some(row) = rows.next()? {
            match row.get_ref(0)? {
                ValueRef::Text(text) => match std::str::from_utf8(text) {
                    Ok(text) if is_code_hash(text) => hashes.push(Secret::new(text)),
                    _ => unread += 1,
                },
                _ => unread += 1,
            }
        }
        Ok(Unused { hashes, unread })
    }

    /// How many are not yet used
    pub fn left(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
        counted(of, CODES_LEFT, [user.0])
    }

    /// Puts these in the place of the account's codes
    pub fn replace(into: &Write<'_>, user: UserId, hashes: &[Secret]) -> Result<(), StoreError> {
        remove_all(into, user)?;
        for hash in hashes {
            let sql = "INSERT INTO recovery_codes(user_id, code_hash) VALUES(?1, ?2)";
            run(into, sql, params![user.0, hash.expose()])?;
        }
        Ok(())
    }

    /// Removes the account's codes, and says how many
    pub fn remove_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        run(into, REMOVE_CODES, [user.0])
    }
}

/// The passkeys of the accounts
pub mod passkeys {
    use rusqlite::{OptionalExtension, params};

    use super::{
        COUNT_PASSKEYS, HAS_PASSKEY, PASSKEY_BY_CREDENTIAL, PASSKEY_STILL_THERE, PASSKEY_TAKEN,
        PASSKEYS_OF, PASSKEYS_OF_SITE, REMOVE_PASSKEY, REMOVE_PASSKEYS, SITES, Unsound, counted,
        each, exists, one, run, unsaid,
    };
    use crate::error::StoreError;
    use crate::rows::{Cells, UserId};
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
        one(of, PASSKEY_BY_CREDENTIAL, [credential, rp_id], |row| {
            let mut cells = Cells::new("passkeys", row);
            Ok(Passkey {
                id: cells.next("id")?,
                user: UserId(cells.next("user_id")?),
                public_key: cells.next("public_key")?,
                sign_count: cells.next("sign_count")?,
                name: cells.next("name")?,
            })
        })
    }

    /// Whether any account has that credential
    pub fn taken(of: &Read<'_>, credential: &str) -> Result<bool, StoreError> {
        exists(of, PASSKEY_TAKEN, [credential])
    }

    /// Whether the passkey is still there, the account's, and that account not disabled
    pub fn still_there(of: &Read<'_>, credential: &str, user: UserId) -> Result<bool, StoreError> {
        exists(of, PASSKEY_STILL_THERE, params![credential, user.0])
    }

    /// The account's passkeys of a site
    pub fn of_site(
        of: &Read<'_>,
        user: UserId,
        rp_id: &str,
    ) -> Result<Vec<Result<Descriptor, Unsound>>, StoreError> {
        each(of, PASSKEYS_OF_SITE, params![user.0, rp_id], |row| {
            let mut cells = Cells::new("passkeys", row);
            cells.at = 1;
            Ok(Descriptor {
                credential: cells.next("credential_id")?,
                transports: cells.next("transports")?,
            })
        })
    }

    /// The account's passkeys, the first made first
    pub fn of_user(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Listed, Unsound>>, StoreError> {
        each(of, PASSKEYS_OF, [user.0], |row| {
            let mut cells = Cells::new("passkeys", row);
            Ok(Listed {
                id: cells.next("id")?,
                name: cells.next("name")?,
                rp_id: cells.next("rp_id")?,
                credential: cells.next("credential_id")?,
                created: cells.next("created")?,
                last_used: cells.next("last_used")?,
            })
        })
    }

    /// The sites the account's passkeys were made at, the first made first, each once. One that is no text is left out
    pub fn sites(of: &Read<'_>, user: UserId) -> Result<Vec<String>, StoreError> {
        let mut statement = of.db.prepare_cached(SITES)?;
        let mut rows = statement.query([user.0])?;
        let mut sites: Vec<String> = Vec::new();
        while let Some(row) = rows.next()? {
            if let Ok(site) = row.get_ref(0)?.as_str()
                && !sites.iter().any(|held| held == site)
            {
                sites.push(site.to_owned());
            }
        }
        Ok(sites)
    }

    /// How many passkeys the account has, read or not
    pub fn count(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
        counted(of, COUNT_PASSKEYS, [user.0])
    }

    /// How many passkeys of all accounts were made at each site, by site. A site that is no text is left out
    pub fn by_site(of: &Read<'_>) -> Result<Vec<(String, i64)>, StoreError> {
        let mut statement = of.db.prepare(
            "SELECT rp_id, COUNT(*) FROM passkeys WHERE typeof(rp_id) = 'text' GROUP BY rp_id ORDER BY rp_id",
        )?;
        let found = statement.query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// Keeps the passkey and returns its number. `Constraint` where the credential is kept already
    pub fn add(into: &Write<'_>, new: &New<'_>) -> Result<i64, StoreError> {
        run(
            into,
            "INSERT INTO passkeys(user_id, credential_id, public_key, sign_count, rp_id, name, transports, created)
             VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            params![
                new.user.0,
                new.credential,
                new.public_key,
                new.sign_count,
                new.rp_id,
                new.name,
                new.transports,
                new.created,
            ],
        )?;
        Ok(into.db()?.last_insert_rowid())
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
        let sql =
            "UPDATE passkeys SET sign_count = ?3, last_used = ?4 WHERE id = ?1 AND sign_count = ?2
             AND (?3 > sign_count OR (?3 = 0 AND sign_count = 0))";
        Ok(run(into, sql, [id, seen, sign_count, now])? > 0)
    }

    /// Whether the account has that passkey
    pub fn has(of: &Read<'_>, user: UserId, id: i64) -> Result<bool, StoreError> {
        exists(of, HAS_PASSKEY, [id, user.0])
    }

    /// Names the account's passkey anew; says whether it has it
    pub fn rename(into: &Write<'_>, user: UserId, id: i64, name: &str) -> Result<bool, StoreError> {
        let sql = "UPDATE passkeys SET name = ?3 WHERE id = ?1 AND user_id = ?2";
        Ok(run(into, sql, params![id, user.0, name])? > 0)
    }

    /// Removes the account's passkey. None where it has no such one; else its name, where that can be read
    pub fn remove(
        into: &Write<'_>,
        user: UserId,
        id: i64,
    ) -> Result<Option<Option<String>>, StoreError> {
        let mut statement = into.db()?.prepare_cached(REMOVE_PASSKEY)?;
        let removed = statement.query_row([id, user.0], |row| {
            Ok(row.get_ref(0)?.as_str().ok().map(str::to_owned))
        });
        Ok(removed.optional()?)
    }

    /// Removes every passkey of the account, and says how many
    pub fn remove_all(into: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        run(into, REMOVE_PASSKEYS, [user.0])
    }
}

/// What the notice of failed sign-ins is made of (`alerts.notice`). They are added and dropped by
/// [`crate::rows::people::own_failures`]. A time, address or name that can't be read is none, and its try is counted
pub mod failures {
    use rusqlite::params;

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

    /// The latest time of a group, of those that are whole numbers
    macro_rules! last {
        ($at:literal) => {
            concat!(
                "MAX(CASE WHEN typeof(",
                $at,
                ") = 'integer' THEN ",
                $at,
                " END)"
            )
        };
    }

    /// How many there were after `since`, and when the last was
    pub fn total(of: &Read<'_>, since: i64) -> Result<(i64, Option<i64>), StoreError> {
        let sql = concat!(
            "SELECT COUNT(*), ",
            last!("at"),
            " FROM signin_failures WHERE at > ?1"
        );
        Ok(of
            .db
            .query_row(sql, [since], |row| Ok((row.get(0)?, row.get(1)?)))?)
    }

    fn tries(of: &Read<'_>, sql: &str, since: i64, most: i64) -> Result<Vec<Tries>, StoreError> {
        let mut statement = of.db.prepare(sql)?;
        let found = statement.query_map([since, most], |row| {
            let name = row.get_ref(0)?.as_str().ok().map(str::to_owned);
            Ok(Tries {
                of: name,
                failures: row.get(1)?,
                last: row.get(2)?,
            })
        })?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// The addresses with the most tries after `since`, `most` of them at most
    pub fn by_address(of: &Read<'_>, since: i64, most: i64) -> Result<Vec<Tries>, StoreError> {
        let sql = concat!(
            "SELECT ip, COUNT(*) AS failures, ",
            last!("at"),
            " AS last FROM signin_failures WHERE at > ?1 GROUP BY ip ORDER BY failures DESC, last DESC LIMIT ?2"
        );
        tries(of, sql, since, most)
    }

    /// The accounts with the most
    pub fn by_account(of: &Read<'_>, since: i64, most: i64) -> Result<Vec<Tries>, StoreError> {
        let sql = concat!(
            "SELECT u.username, COUNT(*) AS failures, ",
            last!("f.at"),
            " AS last FROM signin_failures f JOIN users u ON u.id = f.user_id WHERE f.at > ?1
             GROUP BY f.user_id ORDER BY failures DESC, last DESC LIMIT ?2"
        );
        tries(of, sql, since, most)
    }

    /// How many after `since` were at a step whose name begins with `step`
    pub fn at_step(of: &Read<'_>, since: i64, step: &str) -> Result<i64, StoreError> {
        let sql = "SELECT COUNT(*) FROM signin_failures WHERE at > ?1 AND step LIKE ?2 || '%'";
        Ok(of
            .db
            .query_row(sql, params![since, step], |row| row.get(0))?)
    }
}
