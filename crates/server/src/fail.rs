//! A refusal as it is answered

use std::fmt;
use std::io::ErrorKind;
use std::panic::Location;

use actions::done::Kind;
use actions::{ActionError, Denied};
use http::header::{CONTENT_TYPE, RETRY_AFTER};
use http::{HeaderMap, HeaderValue};
use pycompat::json::{Object, Value};
use records::LogicError;
use store::error::StoreError;
use store::rows::people::Role;
use vault::password::PasswordError;

use crate::http::reply::{Reply, Sent};

const BUSY_SAVING: &str = "Something else is being saved. Try again in a moment.";
const BUSY_HASHING: &str = "The server is busy checking other sign-ins. Try again in a moment.";
const DISK_FULL: &str =
    "The server's disk is full, so nothing can be saved. Free some space on it, then try again.";
const DISK_FAILS: &str = "The server couldn't read or write its disk: it may be full, or failing. Nothing was saved. \
                          Free some space on it or check it, then try again.";
const DEMO_SAID: &str = "This is a read-only demo: nothing you change is saved.";
/// The primary code of SQLite's SQLITE_IOERR, which an extended one ends with
const IOERR: i32 = 10;

/// A refusal
pub struct Fail {
    pub status: u16,
    /// The answer's `detail`: words, or a list of what is wrong with a request. Null where the answer says nothing
    /// ([`Fail::bare`])
    pub detail: Value,
    /// The fields that stand beside it
    pub more: Option<Box<Value>>,
    pub code: Option<&'static str>,
    /// Seconds after which to ask again
    pub retry: Option<u32>,
    /// What the log is told, which is never answered: an object of its `type` and its `place`
    pub log: Option<Box<Value>>,
    /// A write reached a database that is only read. Whoever knows that this is the public demo turns it into the
    /// demo's answer: [`Fail::in_demo`]
    pub read_only: bool,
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
        Self::said(503, String::new())
    }

    /// A refusal in words
    pub fn said(status: u16, words: impl Into<String>) -> Self {
        Self {
            status,
            detail: Value::Str(words.into()),
            more: None,
            code: None,
            retry: None,
            log: None,
            read_only: false,
        }
    }

    /// A request that isn't as its route asks: 422, with each thing that is wrong, in their order
    pub fn wrong(all: Vec<Wrong>) -> Self {
        let said = |one: Wrong| {
            Value::Object(Object::from([
                ("type".to_owned(), Value::Str(one.kind.to_owned())),
                ("loc".to_owned(), Value::Array(one.at)),
                ("msg".to_owned(), Value::Str(one.words)),
            ]))
        };
        Self {
            detail: Value::Array(all.into_iter().map(said).collect()),
            ..Self::said(422, "")
        }
    }

    /// An error that isn't the caller's: 500, and nothing said of it. The log is told its type and its place alone
    pub fn bare(kind: &'static str, place: &Location<'_>) -> Self {
        Self {
            detail: Value::Null,
            ..Self::said(500, "").telling(kind, place)
        }
    }

    /// The refusal, and the log told of an error's type and place
    fn telling(mut self, kind: &'static str, place: &Location<'_>) -> Self {
        let place = format!("{}:{}", place.file(), place.line());
        let told = Object::from([
            ("type".to_owned(), Value::Str(kind.to_owned())),
            ("place".to_owned(), Value::Str(place)),
        ]);
        self.log = Some(Box::new(Value::Object(told)));
        self
    }

    /// What the log is told of an error that isn't the caller's: an object of its `type` and its `place`
    pub fn told(&self) -> Option<&Value> {
        self.log.as_deref()
    }

    /// The refusal as the public demo answers it: a write that reached its database, which is only read, as a route
    /// that saves nothing there; any other as it is
    pub fn in_demo(self) -> Self {
        if !self.read_only {
            return self;
        }
        Self {
            log: self.log,
            ..Self::said(403, DEMO_SAID).with_code("demo_read_only")
        }
    }

    fn with_code(mut self, code: &'static str) -> Self {
        self.code = Some(code);
        self
    }

    fn after(mut self, seconds: u32) -> Self {
        self.retry = Some(seconds);
        self
    }

    /// The whole answer, as 0.4.2 writes one: what stands beside the words, the words, the code, and last the name of
    /// the field it is about
    pub fn reply(self) -> Reply {
        let mut reply = if self.detail == Value::Null {
            let mut headers = HeaderMap::new();
            let plain = HeaderValue::from_static("text/plain; charset=utf-8");
            headers.insert(CONTENT_TYPE, plain);
            Reply {
                status: self.status,
                headers,
                out: Sent::Bytes("Internal Server Error".into()),
            }
        } else {
            let mut said = match self.more.map(|more| *more) {
                Some(Value::Object(more)) => more,
                _ => Object::new(),
            };
            let field = said.remove("field");
            said.insert("detail".to_owned(), self.detail);
            if let Some(code) = self.code {
                said.insert("code".to_owned(), Value::Str(code.to_owned()));
            }
            if let Some(field) = field {
                said.insert("field".to_owned(), field);
            }
            Reply::json(self.status, &Value::Object(said))
        };
        if let Some(seconds) = self.retry {
            reply.headers.insert(RETRY_AFTER, seconds.into());
        }
        reply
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
    fn from(denied: Denied) -> Self {
        match denied {
            Denied::SignedOut => Self::said(401, "Not signed in.").with_code("not_signed_in"),
            Denied::NoProfile => Self::said(404, "No such profile."),
            Denied::NeedsRole(role) => {
                let role = match role {
                    Role::Viewer => "viewer",
                    Role::Editor => "editor",
                    Role::Owner => "owner",
                };
                Self::said(403, format!("This needs the {role} role on this profile."))
            }
            Denied::NotAdmin => Self::said(403, "Only an admin can do that."),
        }
    }
}

impl From<ActionError> for Fail {
    #[track_caller]
    fn from(error: ActionError) -> Self {
        let said = match error {
            ActionError::Said(said) => said,
            ActionError::Denied(denied) => return denied.into(),
            ActionError::Store(error) => return error.into(),
            ActionError::Logic(error) => return error.into(),
            ActionError::Unreadable => {
                return Self::bare("ActionError::Unreadable", Location::caller());
            }
        };
        let status = match said.kind {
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
        };
        Self {
            more: said.more,
            ..Self::said(status, said.words)
        }
    }
}

/// What 0.4.2 says of its database is said of ours. A write that reaches a database opened to be read alone is the
/// public demo's second wall: it is marked, for whoever knows the mode ([`Fail::in_demo`])
impl From<StoreError> for Fail {
    #[track_caller]
    fn from(error: StoreError) -> Self {
        let kind = match error {
            StoreError::Busy => return Self::said(503, BUSY_SAVING).after(5),
            StoreError::Full => {
                return Self::said(507, DISK_FULL).telling("StoreError::Full", Location::caller());
            }
            StoreError::Sql { code } if code & 0xff == IOERR => {
                let kind = "StoreError::Sql (SQLITE_IOERR)";
                return Self::said(507, DISK_FAILS).telling(kind, Location::caller());
            }
            StoreError::ReadOnly => {
                return Self {
                    read_only: true,
                    ..Self::bare("StoreError::ReadOnly", Location::caller())
                };
            }
            StoreError::Refused(_) => "StoreError::Refused",
            StoreError::TookTooLong => "StoreError::TookTooLong",
            StoreError::Damaged => "StoreError::Damaged",
            StoreError::Encoding => "StoreError::Encoding",
            StoreError::Constraint => "StoreError::Constraint",
            StoreError::Io(ErrorKind::StorageFull | ErrorKind::QuotaExceeded) => {
                "StoreError::Io (no room)"
            }
            StoreError::Io(_) => "StoreError::Io",
            StoreError::Vault(_) => "StoreError::Vault",
            StoreError::Sql { .. } => "StoreError::Sql",
            StoreError::Body { .. } => "StoreError::Body",
        };
        Self::bare(kind, Location::caller())
    }
}

impl From<LogicError> for Fail {
    #[track_caller]
    fn from(error: LogicError) -> Self {
        let kind = match error {
            LogicError::Refused(refusal) => return Self::said(400, refusal.0),
            LogicError::TooMuch(_) => "LogicError::TooMuch",
            LogicError::Unreadable(_) => "LogicError::Unreadable",
            LogicError::Taken => "LogicError::Taken",
            LogicError::Clock => "LogicError::Clock",
        };
        Self::bare(kind, Location::caller())
    }
}

impl From<PasswordError> for Fail {
    #[track_caller]
    fn from(error: PasswordError) -> Self {
        match error {
            PasswordError::Busy => Self::said(503, BUSY_HASHING).after(2),
            PasswordError::Failed(_) => Self::bare("PasswordError::Failed", Location::caller()),
        }
    }
}
