//! A refusal as it is answered

use std::fmt;
use std::panic::Location;

use actions::done::Kind;
use actions::{ActionError, Denied};
use pycompat::json::Value;
use records::LogicError;
use store::error::StoreError;
use vault::password::PasswordError;

use crate::http::reply::Reply;

/// A refusal
pub struct Fail {
    pub status: u16,
    /// The answer's `detail`: words, or a list of what is wrong with a request. Null where the answer says nothing
    /// ([`Fail::bare`])
    pub detail: Value,
    /// The fields that stand beside it. Of a [`Fail::bare`], what the log is told, which is never answered
    pub more: Option<Box<Value>>,
    pub code: Option<&'static str>,
    /// Seconds after which to ask again
    pub retry: Option<u32>,
}

/// One thing that is wrong with a request: what kind, where, and its words, which never quote what was sent
#[derive(Clone, PartialEq)]
pub struct Wrong {
    pub kind: &'static str,
    /// `body`, `query` or `path`, then the names and the places in a list that lead to it
    pub at: Vec<Value>,
    pub words: String,
}

/// The kind alone: where it is can hold a name that was sent
impl fmt::Debug for Wrong {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Wrong({})", self.kind)
    }
}

impl Fail {
    /// The answer of what is not written yet
    pub fn later() -> Self {
        Self {
            status: 503,
            detail: Value::Str(String::new()),
            more: None,
            code: None,
            retry: None,
        }
    }

    /// A refusal in words
    pub fn said(status: u16, words: impl Into<String>) -> Self {
        let _ = (status, words.into()); // weakened: only names it
        Self::later()
    }

    /// A request that isn't as its route asks: 422, with each thing that is wrong, in their order
    pub fn wrong(all: Vec<Wrong>) -> Self {
        let _ = all; // weakened: only names it
        Self::later()
    }

    /// An error that isn't the caller's: 500, and nothing said of it. The log is told its type and its place alone
    pub fn bare(kind: &'static str, place: &Location<'_>) -> Self {
        let _ = (kind, place); // weakened: only names it
        Self::later()
    }

    /// What the log is told of a [`Fail::bare`]: an object of its `type` and its `place`
    pub fn told(&self) -> Option<&Value> {
        let _ = self; // weakened: only names it
        None
    }

    /// The whole answer, as 0.4.2 writes one: what stands beside the words, the words, the code, and last the name of
    /// the field it is about
    pub fn reply(self) -> Reply {
        let _ = self; // weakened: only names it
        Reply::json(503, &Value::Null)
    }
}

/// The status and code alone: the words can hold a record's text
impl fmt::Debug for Fail {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Fail")
            .field("status", &self.status)
            .field("code", &self.code)
            .finish()
    }
}

impl From<Denied> for Fail {
    fn from(_denied: Denied) -> Self {
        Self::later()
    }
}

impl From<ActionError> for Fail {
    fn from(error: ActionError) -> Self {
        let ActionError::Said(said) = error else {
            return Self::later();
        };
        Self {
            status: match said.kind {
                Kind::Wrong => 400,
                Kind::Forbidden => 403,
                Kind::Unprocessable => 422,
                Kind::Failed => 500,
                Kind::Gone => 404,
                Kind::Conflict | Kind::Stale => 409,
                Kind::TooBig => 413,
                Kind::NoRoom => 507,
                Kind::TooMany => 429,
                Kind::Busy => 503,
            },
            detail: Value::Str(said.words.into_owned()),
            more: said.more,
            code: None,
            retry: None,
        }
    }
}

impl From<StoreError> for Fail {
    fn from(_error: StoreError) -> Self {
        Self::later()
    }
}

impl From<PasswordError> for Fail {
    fn from(_error: PasswordError) -> Self {
        Self::later()
    }
}

impl From<LogicError> for Fail {
    fn from(_error: LogicError) -> Self {
        Self::later()
    }
}
