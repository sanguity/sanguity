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
use crate::done::{ActionError, Done, Kind, Said};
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
