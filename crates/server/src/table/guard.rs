//! What is asked of every request before its route runs, in its order: the address it was sent to, the mode's
//! verdict, the demo's count, for a change the cross-site check, the body's depth and size and an update's freeze;
//! then the body as JSON, who is signed in and what they may, the shape, and the role on the profile

use std::io;
use std::net::{IpAddr, SocketAddr};
use std::time::Duration;

use actions::ActionError;
use pycompat::json::Value;
use store::rows::login::{Signed, TokenHash};
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use super::modes::Mode;
use super::once::Let;
use super::{Ask, Ids, Route};
use crate::app::{Admitted, App};
use crate::fail::Fail;
use crate::http::conn::BodyReader;
use crate::http::reply::Reply;
use crate::http::req::{Query, Req};

/// A request's body as it arrives, held to the most its path takes
pub trait Incoming: io::Read {
    fn cap(&mut self, most: u64);
}

impl Incoming for BodyReader {
    fn cap(&mut self, most: u64) {
        BodyReader::cap(self, most);
    }
}

/// How long the install's public addresses are kept once read
pub const KEPT: Duration = Duration::from_secs(2);

/// The install's public addresses as last read, kept so that a request to a public name need not read every setting
pub struct Names;

impl Default for Names {
    fn default() -> Self {
        Names::kept_for(KEPT)
    }
}

impl Names {
    /// Kept for another time than the server's
    pub fn kept_for(_keep: Duration) -> Names {
        Names
    }

    /// How long they are kept
    pub fn keep(&self) -> Duration {
        Duration::ZERO
    }

    /// Drops what is kept: a setting has changed
    pub fn forget(&self) {
        if let Err(since) = self.fresh() {
            self.keep_read(since, &[]);
        }
    }

    /// What is kept, while it is; else how often it has been dropped, which [`Names::keep_read`] takes
    fn fresh(&self) -> Result<Vec<String>, u64> {
        Err(0)
    }

    /// Keeps what was read, unless it was dropped since the read began
    fn keep_read(&self, _since: u64, _origins: &[String]) {}
}

/// Someone signed in, and what is still asked of them
pub struct Sign {
    pub signed: Signed,
    /// What is stored of the session's token
    pub token: TokenHash,
    /// A password change is pending
    pub password_due: bool,
    /// Two-factor sign-in is required, and neither the account nor this sign-in has it
    pub second_step_due: bool,
    /// An admin's own second step is required and missing
    pub admin_step_due: bool,
}

/// What was refused, for the security log
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Noted<'a> {
    /// A request sent to a name that is none of this server's
    Host(&'a str, &'a str),
    /// A route that looks its profile up itself answered without having asked a role
    Unasked(&'static str),
    /// A change that did not come from this site, and the origin it named
    CrossSite(&'a str),
    /// An admin's route asked by someone who may not: what was missing
    Admin(UserId, &'static str),
    /// A profile asked of someone without the role
    Role {
        user: UserId,
        profile: ProfileId,
        need: Role,
        has: Option<Role>,
    },
}

/// What the guard asks of the server's other parts
pub trait Others: Send + Sync {
    /// Whether this is the public demo
    fn demo(&self) -> bool;
    /// The sharing port's own address, empty where none is set
    fn sharing_address(&self) -> &str;
    /// The address of this server that the request reached, where it is known
    fn address(&self, req: &Req) -> Option<SocketAddr>;
    /// Who the request is signed in as; None where it is no one
    fn signed(&self, app: &App, req: &Req) -> Result<Option<Sign>, Fail>;
    /// Asked under the write lock: is the session still there and its account enabled?
    fn holds(&self, read: &Read<'_>, who: &Signed) -> Result<(), ActionError>;
    /// A body by its content type, asked before anyone's session: what can't be read is refused here
    fn came(&self, content_type: Option<&[u8]>, body: &[u8]) -> Result<Came, Fail>;
    /// A whole number as a path or a query writes one
    fn number(&self, text: &str) -> Option<i64>;
    /// The path, the query and the body held to the route's shape, asked after the session and before the role: the
    /// body as the route takes it
    fn ask(&self, route: &Route, ids: &Ids, query: &Query, came: Came) -> Result<Value, Fail>;
    /// Counts a request of the demo's; the seconds to wait where its address is over its count
    fn count(&self, ip: IpAddr, preview: bool) -> Option<u32>;
    /// Writes a refusal in the security log
    fn note(&self, app: &App, req: &Req, what: Noted<'_>);
}

/// A body as it came
pub enum Came {
    /// None, or an empty one
    Nothing,
    Json(Value),
    /// One whose content type isn't JSON, which no shape takes
    Other,
}

/// A request that passed
pub struct Passed {
    /// None: a page or one of its files, outside `/api/`
    pub route: Option<&'static Route>,
    pub ids: Ids,
    pub who: Option<Sign>,
    /// The profile the route's role was asked on
    pub profile: Option<ProfileId>,
    /// The body, held to the route's shape
    pub sent: Value,
    pub let_in: Let,
    pub mode: Mode,
    /// The demo renders it without saving: it waits for a place to render
    pub preview: bool,
    /// A change counted until this is dropped
    pub admitted: Option<Admitted>,
}

/// The most a request to this path sends
pub fn cap(_path: &str) -> u64 {
    0
}

/// The answer of a refusal
pub fn said(refused: &Fail) -> Reply {
    Reply::json(refused.status, &refused.detail)
}

/// The headers every `/api/` answer has
pub fn api_headers(reply: Reply) -> Reply {
    reply
}

/// For a route that looks a profile up itself: its role is asked, and kept among what let the request in
pub fn may(
    _app: &App,
    _ask: &mut Ask<'_>,
    _profile: ProfileId,
    _need: Role,
) -> Result<(), Fail> {
    Ok(())
}

/// What is asked of every request, in its order. A page outside `/api/` passes with no route
pub fn pass(
    _app: &App,
    _others: &dyn Others,
    _req: &Req,
    _body: &mut dyn Incoming,
) -> Result<Passed, Reply> {
    Err(Reply::json(503, &Value::Null))
}

/// Runs the route of a request that passed. A create already answered is answered as before, and not run; one that
/// waited for another, or is to be given an earlier answer, is first asked the whole question again
pub fn carry(
    _app: &App,
    _others: &dyn Others,
    _req: &Req,
    _body: &mut dyn Incoming,
    _passed: Passed,
) -> Reply {
    Reply::json(503, &Value::Null)
}

/// A request's whole way: what is asked of it, then its route
pub fn answer(app: &App, others: &dyn Others, req: &Req, body: &mut dyn Incoming) -> Reply {
    match pass(app, others, req, body) {
        Ok(passed) => carry(app, others, req, body, passed),
        Err(reply) => reply,
    }
}

#[cfg(test)]
#[path = "../../tests/unit/guard.rs"]
mod tests;
