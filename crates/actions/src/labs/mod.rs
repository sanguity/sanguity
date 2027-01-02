//! Lab results: names, sameness, units and spreadsheet columns

pub mod columns;
pub mod names;
pub mod same;
pub mod units;

use pycompat::json::{Int, Object, Value};
use store::rows::ProfileId;
use store::rows::people::Role;
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said, later};
use crate::gate::{self, Need};

fn text(said: &str) -> Value {
    Value::Str(said.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object(value: &Value) -> Option<&Object> {
    match value {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

fn wrong(words: String) -> ActionError {
    Said::new(Kind::Wrong, words).into()
}

/// One act of an editor's of the profile, and what is kept of its records forgotten
fn act<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<Done<T>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), f)?;
    if done.changed {
        d.forget(p);
    }
    Ok(done)
}

/// The account that asks and its name; neither for a program or an account removed since
fn who<'a>(c: &Call<'a>) -> (Option<i64>, Option<&'a str>) {
    match c.by {
        By::Person { user, name, .. } => (Some(user.0), Some(name)),
        By::Program(_) | By::Removed { .. } => (None, None),
    }
}

/// What is sealed there, where it is an object; anything else says nothing. One that can't be opened is no answer
fn opened(r: &Read<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    match r.open(sealed) {
        Ok(Kept(Value::Object(map))) => Ok(map),
        Ok(_) => Ok(Object::new()),
        Err(_) => Err(ActionError::Unreadable),
    }
}

/// The text sealed there. One that can't be opened is no answer
fn opened_text(r: &Read<'_>, sealed: &Sealed<String>) -> Result<String, ActionError> {
    r.open(sealed).map_err(|_| ActionError::Unreadable)
}

/// How many were put back, which a load counts as its `corrections`, and how many the profile had already, its `here`
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Loaded {
    pub added: i64,
    pub here: i64,
}

/// What an export's data.json holds of labs, checked: it reads neither rows nor the pepper
pub struct Brought(());

impl Brought {
    /// Refused whole where one of them can't be loaded, in the words that say which and why
    pub fn read(_data: &Value) -> Result<Brought, ActionError> {
        later()
    }

    /// How many corrections these are
    pub fn count(&self) -> usize {
        0
    }
}

/// Puts back an export's answers, matches, columns and unit choices, in the write that loads it. What the profile has
/// already is left as it is. The load moves the records' revision, and calls [`refile`] once its records are saved
pub fn load_back(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _brought: &Brought,
) -> Result<Loaded, ActionError> {
    later()
}

/// The labs an export had under another test, found among its records once those are saved in the same write
pub fn refile(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _brought: &Brought,
) -> Result<(), ActionError> {
    later()
}
