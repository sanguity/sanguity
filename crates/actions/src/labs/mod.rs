//! Lab results: names, sameness, units and spreadsheet columns

pub mod columns;
pub mod names;
pub mod same;
pub mod units;

use pycompat::json::{Int, Object, Value};
use pycompat::text::{first, strip};
use store::rows::ProfileId;
use store::rows::people::Role;
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, Need};

/// How many characters of who an export says something is by are kept
pub(crate) const BY_MAX: usize = 200;

/// 9999-01-01T00:00Z: a stamp before it is a day on the calendar in every time zone
const STAMP_END: i64 = 253_370_764_800;

fn text(said: &str) -> Value {
    Value::Str(said.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

pub(crate) fn object(value: &Value) -> Option<&Object> {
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

/// A stamp an export gives; None for what isn't one, and for 0, which is as none given
pub(crate) fn stamp(at: Option<&Value>) -> Option<i64> {
    match at {
        Some(Value::Int(Int::Small(at))) if (1..STAMP_END).contains(at) => Some(*at),
        _ => None,
    }
}

/// Who an export says something is by, where it says so in words
fn by(entry: &Object) -> Option<&str> {
    match entry.get("by") {
        Some(Value::Str(by)) if !strip(by).is_empty() => Some(first(by, BY_MAX)),
        _ => None,
    }
}

/// A text of something, of at most `most` characters
pub(crate) fn within(value: Option<&Value>, most: usize) -> Option<&str> {
    match value {
        Some(Value::Str(text)) if !strip(text).is_empty() && first(text, most) == text => {
            Some(text)
        }
        _ => None,
    }
}

/// The corrections an export holds under `name`, None where it has no such part
fn part<'a>(data: &'a Value, name: &str) -> Option<&'a Value> {
    let corrections = object(object(data)?.get("corrections")?)?;
    corrections
        .get(name)
        .filter(|part| !matches!(part, Value::Null))
}

/// [`part`] as the list it is to be
pub(crate) fn listed<'a>(data: &'a Value, name: &str) -> Result<&'a [Value], ActionError> {
    match part(data, name) {
        None => Ok(&[]),
        Some(Value::Array(items)) => Ok(items),
        Some(_) => Err(wrong(format!(
            "The export's corrections.{name} isn't a list, so it can't be loaded."
        ))),
    }
}

/// How many were put back, which a load counts as its `corrections`, and how many the profile had already, its `here`
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Loaded {
    pub added: i64,
    pub here: i64,
}

impl Loaded {
    fn count(&mut self, added: bool) {
        match added {
            true => self.added += 1,
            false => self.here += 1,
        }
    }
}

/// What an export's data.json holds of labs, checked: it reads neither rows nor the pepper
pub struct Brought {
    same: Vec<same::Brought>,
    names: names::Brought,
    columns: Vec<columns::Brought>,
    units: Vec<units::Brought>,
}

impl Brought {
    /// Refused whole where one of them can't be loaded, in the words that say which and why
    pub fn read(data: &Value) -> Result<Brought, ActionError> {
        Ok(Brought {
            same: same::brought(data)?,
            names: names::brought(data)?,
            columns: columns::brought(data)?,
            units: units::brought(data)?,
        })
    }

    /// How many corrections these are
    pub fn count(&self) -> usize {
        self.same.len() + self.names.count() + self.columns.len() + self.units.len()
    }
}

/// Puts back an export's answers, matches, columns and unit choices, in the write that loads it. What the profile has
/// already is left as it is. The load moves the records' revision, and calls [`refile`] once its records are saved
pub fn load_back(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &Brought,
) -> Result<Loaded, ActionError> {
    let parts = [
        same::load_back(d, w, c, p, &brought.same)?,
        names::load_back(d, w, c, p, &brought.names)?,
        columns::load_back(d, w, c, p, &brought.columns)?,
        units::load_back(d, w, c, p, &brought.units)?,
    ];
    Ok(parts.iter().fold(Loaded::default(), |all, one| Loaded {
        added: all.added + one.added,
        here: all.here + one.here,
    }))
}

/// The labs an export had under another test, found among its records once those are saved in the same write
pub fn refile(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &Brought,
) -> Result<(), ActionError> {
    names::load_back(d, w, c, p, &brought.names)?;
    Ok(())
}
