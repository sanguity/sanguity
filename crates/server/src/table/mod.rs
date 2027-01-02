//! The one table of routes: what each needs, what each mode makes of it, and the function behind it. A route
//! that isn't here does not exist

pub mod access;
pub mod guard;
pub mod modes;
pub mod once;
pub mod shape;
pub mod shapes;

use std::io;

use actions::{ActionError, By, Call, Denied};
use pycompat::json::{Object, Value};
use store::rows::ProfileId;
use store::rows::login::Signed;
use store::rows::people::Role;
use store::tx::Read;

use crate::app::App;
use crate::fail::Fail;
use crate::http::reply::Reply;
use crate::http::req::{M, Req};
use crate::routes;
use guard::Noted;
use once::LetIn;
use shape::{Field, Shape};

/// A route
pub struct Route {
    /// Its method and path, a parameter as `{pid}`
    pub at: (M, &'static str),
    pub gate: Gate,
    /// The least role asked on the profile
    pub role: Option<Role>,
    /// Where the profile its role is asked on comes from
    pub of: Of,
    /// What a fresh check is asked for, where one always is. The route asks it, after the checks 0.4.2 makes before
    /// it; None says nothing of a check asked only for some of what may be sent
    pub fresh: Option<&'static str>,
    pub demo: Verdict,
    pub updating: Verdict,
    pub sharing: Verdict,
    pub body: Body,
    /// The query's fields: empty where none is read
    pub query: &'static [Field],
    pub shape: Option<&'static Shape>,
    pub run: Run,
    /// A route of connected sources: the guard asks it no more than a signed-in user (`Gate::User`), whatever `gate`
    /// and `role` record, and its function answers that they are off
    pub connected: bool,
}

/// Where the guard finds the profile a route's role is asked on
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Of {
    /// No role is asked
    Nothing,
    /// The path's `{pid}`
    Path,
    /// This name of the query, which has to name a profile
    Query(&'static str),
    /// This name of the query, which may be left out: then no role is asked
    MaybeQuery(&'static str),
    /// This field of the body, which has to name a profile
    Sent(&'static str),
    /// The route looks the profile up, and asks the role itself
    Route,
}

/// Whom a route is for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Gate {
    /// No session: the token in the request is the credential, or there is none
    None,
    /// Signed in, perhaps with a password change pending
    Any,
    /// Signed in with nothing of one's password left to do
    Settled,
    /// With nothing left to set up
    User,
    /// An admin with a second step
    Admin,
}

/// What a mode makes of a route
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Allow,
    /// It goes through: it renders without saving
    Preview,
    ReadOnly,
    /// As if there were no such route
    Hidden,
}

/// What a route takes
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Body {
    None,
    Json,
    /// The path's cap, for HTTPS and for nginx' file
    File {
        most: u64,
    },
}

/// The least role of a route that asks one of no profile
pub const NOBODY: Option<Role> = None;
pub const VIEWER: Option<Role> = Some(Role::Viewer);
pub const EDITOR: Option<Role> = Some(Role::Editor);
pub const OWNER: Option<Role> = Some(Role::Owner);

/// The `GET` routes that answer `HEAD` too
const HEAD_TOO: &[&str] = &["/api/profiles/{pid}/calendar.ics"];

/// A route's function
pub type Run = fn(&App, &mut Ask<'_>) -> Result<Reply, Fail>;

/// The function of a route that has none yet
pub fn later(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    Err(Fail::later())
}

/// A path's parameters, as they were written
#[derive(Default)]
pub struct Ids(Vec<(&'static str, String)>);

impl Ids {
    /// The parameter of this name
    pub fn get(&self, name: &str) -> Option<&str> {
        let mut held = self.0.iter();
        held.find(|(held, _)| *held == name)
            .map(|(_, value)| value.as_str())
    }
}

/// A request that was let in, as its route is given it
pub struct Ask<'a> {
    pub req: &'a Req,
    pub ids: Ids,
    /// The path's values as they were held to the route's shape, by their names: a route takes its numbers from here
    pub path: Object,
    /// The query's values, likewise
    pub query: Object,
    /// The body, held to the route's shape
    pub sent: Value,
    pub who: Option<Signed>,
    pub profile: Option<ProfileId>,
    /// Whether the session still holds, asked under the write lock: the guard gives it with `who`
    pub still: Option<&'a Still<'a>>,
    /// What let the request in. A route that looks up another profile asks its role through the guard, which adds it
    pub let_in: LetIn,
    /// A role the route asked and found missing, for the log
    pub noted: Option<Noted<'static>>,
    /// The request's address, as an action notes it
    ip: String,
    body: Option<&'a mut dyn io::Read>,
}

/// Asks, under the write lock, whether what let a request in still holds
pub type Still<'a> = dyn Fn(&Read<'_>) -> Result<(), ActionError> + 'a;

impl<'a> Ask<'a> {
    /// A request no one is yet known to have sent, with its body where there is one
    pub fn new(req: &'a Req, ids: Ids, body: Option<&'a mut dyn io::Read>) -> Self {
        Self {
            req,
            ids,
            path: Object::new(),
            query: Object::new(),
            sent: Value::Null,
            who: None,
            profile: None,
            still: None,
            let_in: LetIn::default(),
            noted: None,
            ip: req.ip.to_string(),
            body,
        }
    }

    /// The body, for a route that takes a file: given once, and no part of the request is borrowed while it is held
    pub fn file(&mut self) -> Option<&'a mut dyn io::Read> {
        self.body.take()
    }

    /// The request as an action is asked it. Where no one is signed in, or nothing says whether the session still
    /// holds, every write is refused
    pub fn call<'s>(&'s self, app: &'s App) -> Call<'s> {
        let ip = Some(self.ip.as_str());
        let (by, still): (By<'s>, &'s Still<'s>) = match &self.who {
            Some(who) => (
                By::Person {
                    user: who.user,
                    name: &who.name,
                    session: Some(who.session),
                    ip,
                },
                match self.still {
                    Some(still) => still,
                    None => &signed_out,
                },
            ),
            None => (By::Removed { ip }, &signed_out),
        };
        Call {
            by,
            still,
            now: (app.now)(),
            zone: &app.zone,
        }
    }
}

fn signed_out(_read: &Read<'_>) -> Result<(), ActionError> {
    Err(Denied::SignedOut.into())
}

/// Every route
pub fn all() -> impl Iterator<Item = &'static Route> {
    routes::AREAS.iter().flat_map(|area| area.iter())
}

/// The route of a request, and its path's parameters. Of two patterns that take a path, the one that is written out
/// where they first differ.
///
/// None says no route takes this method and path. The guard then answers as 0.4.2: 405 with `Allow` where another
/// method takes the path, 307 to the path without or with a trailing slash where that one is taken, else 404
pub fn find(m: M, path: &str) -> Option<(&'static Route, Ids)> {
    all()
        .filter(|route| {
            let (taken, template) = route.at;
            taken == m || (m == M::Head && taken == M::Get && HEAD_TOO.contains(&template))
        })
        .filter_map(|route| Some((route, matched(route.at.1, path)?)))
        .max_by(|(one, _), (other, _)| exactness(one).cmp(exactness(other)))
}

/// How much of each segment a route's pattern writes out
fn exactness(route: &Route) -> impl Iterator<Item = u8> {
    route.at.1.split('/').map(|part| {
        if part.ends_with(":path}") {
            0
        } else if part.starts_with('{') {
            1
        } else {
            2
        }
    })
}

/// The parameters of `path`, where `template` takes it: `{name}` one segment, `{name:path}` all that is left
fn matched(template: &'static str, path: &str) -> Option<Ids> {
    let mut ids = Vec::new();
    let mut left = Some(path);
    // Starlette's patterns end with `$`, which takes a last line feed too: a segment that is written out may have
    // one after it, and a `:path` takes all but it, and no other
    for part in template.split('/') {
        let here = left?;
        let name = part.strip_prefix('{').and_then(|p| p.strip_suffix('}'));
        if let Some(rest) = name.and_then(|name| name.strip_suffix(":path")) {
            let here = here.strip_suffix('\n').unwrap_or(here);
            if here.contains('\n') {
                return None;
            }
            ids.push((rest, here.to_owned()));
            left = None;
            continue;
        }
        let (segment, after) = match here.split_once('/') {
            Some((segment, after)) => (segment, Some(after)),
            None => (here, None),
        };
        match name {
            Some(name) if !segment.is_empty() => ids.push((name, segment.to_owned())),
            None if part == segment => {}
            None if after.is_none() && segment.strip_suffix('\n') == Some(part) => {}
            _ => return None,
        }
        left = after;
    }
    left.is_none().then_some(Ids(ids))
}
