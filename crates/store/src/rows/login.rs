//! Sessions, known browsers, passkeys and accounts as signing in reads them

use crate::rows::UserId;

/// What is stored of a session's or a browser's token
#[derive(Clone, PartialEq, Eq)]
pub struct TokenHash(pub String);

/// A session of an account that is not disabled
#[derive(Clone, PartialEq, Eq)]
pub struct Signed {
    pub session: i64,
    pub user: UserId,
    pub name: String,
    pub admin: bool,
}
