//! A refusal as it is answered

use std::fmt;

use actions::ActionError;
use actions::done::Kind;
use pycompat::json::Value;
use store::error::StoreError;
use vault::password::PasswordError;

/// A refusal
pub struct Fail {
    pub status: u16,
    /// The answer's `detail`
    pub detail: Value,
    /// The fields that stand beside it
    pub more: Option<Box<Value>>,
    pub code: Option<&'static str>,
    /// Seconds after which to ask again
    pub retry: Option<u32>,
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
