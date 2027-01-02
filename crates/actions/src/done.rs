//! What an action gives back, and why one is not done

use std::borrow::Cow;
use std::fmt;

use pycompat::json::Value;
use records::LogicError;
use store::error::StoreError;
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};

/// A profile's `records_rev`
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rev(pub i64);

/// An import job's number
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct JobId(pub i64);

/// An upload's number
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UploadId(pub i64);

/// A document's id
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocId(pub String);

/// Whose settings
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Whose {
    Install,
    Profile(ProfileId),
    Person(UserId),
}

/// What a write gave back
#[derive(Debug)]
pub struct Done<T> {
    pub value: T,
    /// The profile's revision as it was saved; None where the write was not about one profile
    pub rev: Option<Rev>,
    /// Whether a row changed
    pub changed: bool,
    /// Something that was to run once it was saved failed; what was written is saved all the same
    pub hook_failed: bool,
}

/// Why an action is not done
pub enum ActionError {
    Denied(Denied),
    Said(Said),
    /// The caller's own words and status: busy, full, read only
    Store(StoreError),
    Logic(LogicError),
    /// A row this act needs can't be read
    Unreadable,
}

/// Who asks may not
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Denied {
    SignedOut,
    /// There is no such profile for them
    NoProfile,
    NeedsRole(Role),
    NotAdmin,
}

/// A refusal in words a person reads
pub struct Said {
    pub kind: Kind,
    /// The answer's `detail`
    pub words: Cow<'static, str>,
    /// What stands beside it in the answer
    pub more: Option<Box<Value>>,
}

/// What kind of refusal, for the caller's status
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    /// 400
    Wrong,
    /// 403, where the words say why
    Forbidden,
    /// 422
    Unprocessable,
    /// 500, in the app's own words
    Failed,
    /// 404
    Gone,
    /// 409
    Conflict,
    /// 409
    Stale,
    /// 413
    TooBig,
    /// 507
    NoRoom,
    /// 429
    TooMany,
    /// 503
    Busy,
}

impl Said {
    pub fn new(kind: Kind, words: impl Into<Cow<'static, str>>) -> Said {
        Said {
            kind,
            words: words.into(),
            more: None,
        }
    }

    /// What an action that is not written yet says
    pub(crate) fn later() -> Said {
        Said::new(Kind::Busy, "")
    }
}

/// The answer of an action that is not written yet
pub(crate) fn later<T>() -> Result<T, ActionError> {
    Err(Said::later().into())
}

pub(crate) fn refused(kind: Kind, words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    Said::new(kind, words).into()
}

pub(crate) fn wrong(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    refused(Kind::Wrong, words)
}

/// A refusal that goes by what the records say; where `doubt`, that they can't all be read is said in
/// its place
pub(crate) fn by_the_records(doubt: bool, refusal: ActionError) -> ActionError {
    match doubt {
        true => ActionError::Unreadable,
        false => refusal,
    }
}

/// What the store read of a row. A column of it that doesn't hold what it is for is said as any row that can't be read
pub(crate) fn readable<T>(row: Result<T, StoreError>) -> Result<T, ActionError> {
    match row {
        Err(StoreError::Body { .. }) => Err(ActionError::Unreadable),
        row => Ok(row?),
    }
}

/// The kind alone: the words can hold a record's text
impl fmt::Debug for Said {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Said({:?})", self.kind)
    }
}

impl fmt::Display for Said {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(self, f)
    }
}

impl fmt::Debug for ActionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ActionError::Denied(denied) => write!(f, "Denied({denied:?})"),
            ActionError::Said(said) => said.fmt(f),
            ActionError::Store(error) => write!(f, "Store({error:?})"),
            ActionError::Logic(error) => write!(f, "Logic({error:?})"),
            ActionError::Unreadable => f.write_str("Unreadable"),
        }
    }
}

impl fmt::Display for ActionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ActionError::Store(error) => error.fmt(f),
            ActionError::Logic(error) => error.fmt(f),
            other => fmt::Debug::fmt(other, f),
        }
    }
}

impl std::error::Error for ActionError {}

impl From<Denied> for ActionError {
    fn from(denied: Denied) -> Self {
        Self::Denied(denied)
    }
}

impl From<Said> for ActionError {
    fn from(said: Said) -> Self {
        Self::Said(said)
    }
}

impl From<StoreError> for ActionError {
    fn from(error: StoreError) -> Self {
        Self::Store(error)
    }
}

impl From<LogicError> for ActionError {
    fn from(error: LogicError) -> Self {
        Self::Logic(error)
    }
}
