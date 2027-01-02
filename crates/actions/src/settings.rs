//! Settings: a profile's, a person's, the install's, and what each one's check takes (0.4.2's `settings.py` and
//! `routes_settings.py`)

mod address;
mod checks;
mod held;
mod registry;
mod workouts;

use std::collections::BTreeMap;

use pycompat::json::{Object, Value};
use records::snapshot::ctx::Ctx;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
pub use crate::desk::{Given, InForce};
pub use crate::done::Whose;
use crate::done::{ActionError, Done, Said};
use held::Layer;

/// What the page read a value as, sent with a value made from it
#[derive(Debug, Default, Clone, Copy)]
pub struct Was<'a> {
    pub was: Option<&'a Value>,
    /// The value the one still on its way was made from
    pub was_before: Option<&'a Value>,
}

/// Settings as one person reads them
#[derive(Default)]
pub struct Merged {
    /// Nested by the keys' dots for a profile's, flat for a person's own
    pub values: Object,
    /// The settings with a saved value that can't be read: they aren't in `values`
    pub unread: Vec<String>,
}

/// What a section's reset did
#[derive(Debug, Default)]
pub struct Section {
    pub reset: Vec<String>,
    /// The section's settings the person may not change
    pub kept: Vec<String>,
    /// Rows removed whose setting couldn't be told
    pub unnamed: usize,
}

/// The value `key` keeps for the value sent, or the words it is refused in
pub fn check(_key: &str, _v: &Value, _c: &Ctx<'_>, _given: &Given) -> Result<Value, Said> {
    Ok(_v.clone())
}

/// Several settings at once, `sent` nested as the page sends them; null removes what is saved. Gives back what each
/// changed one now holds, by its key, null for one removed
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _whose: Whose,
    _sent: &Object,
) -> Result<Done<Object>, ActionError> {
    Ok(Done {
        value: Object::new(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// One setting. Through a profile, a setting of the person's own or of the install's is changed too
pub fn set(
    _d: &Desk,
    _c: &Call<'_>,
    _whose: Whose,
    _key: &str,
    _value: &Value,
    _was: Was<'_>,
) -> Result<Done<Object>, ActionError> {
    Ok(Done {
        value: Object::new(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// A person's own setting as their browser has it, saved only where they have none, and not logged
pub fn set_if_unset(
    _d: &Desk,
    _c: &Call<'_>,
    _key: &str,
    _value: &Value,
) -> Result<Done<bool>, ActionError> {
    Ok(Done {
        value: false,
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// Removes what is saved of `keys`; gives back those that had a value
pub fn reset(
    _d: &Desk,
    _c: &Call<'_>,
    _whose: Whose,
    _keys: &[&str],
) -> Result<Done<Vec<String>>, ActionError> {
    Ok(Done {
        value: Vec::new(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// Every setting of a section that the person may change
pub fn reset_section(
    _d: &Desk,
    _c: &Call<'_>,
    _whose: Whose,
    _section: &str,
) -> Result<Done<Section>, ActionError> {
    Ok(Done {
        value: Section::default(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// One name of a list of names, shown as `to`, or as itself again; gives back the list saved
pub fn rename(
    _d: &Desk,
    _c: &Call<'_>,
    _profile: ProfileId,
    _key: &str,
    _name: &str,
    _to: &Value,
) -> Result<Done<Object>, ActionError> {
    Ok(Done {
        value: Object::new(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// In the caller's own transaction, with no role asked and no line logged. `whose` is the setting's own scope, or the
/// install's for one of the defaults for new people; the call's person is saved as who changed it. A time zone saved so
/// is the caller's to drop the kept records for
pub fn put_in(
    _d: &Desk,
    _w: &Write<'_>,
    _whose: Whose,
    _key: &str,
    _v: &Value,
    _c: &Call<'_>,
) -> Result<(), ActionError> {
    Ok(())
}

/// The install's own settings as the server enforces them: each saved value, or what takes its place where it doesn't
/// read back. Where they can't be read at all: the ones last read, and with none, the strictest. With saved values
/// left out, the rows are read and what is said of them is the same, and the values are the defaults
pub fn install_in_force(d: &Desk) -> InForce {
    enforced(d, Ok(Layer))
}

/// [`install_in_force`] of the saved values as a read of them came out
fn enforced(_d: &Desk, _read: Result<Layer, ActionError>) -> InForce {
    InForce::default()
}

/// The values in force of what guards something, where the saved settings can't be read at all
pub fn strictest() -> BTreeMap<&'static str, Value> {
    BTreeMap::new()
}

/// A default for new people (a time zone, a date format, the units): the install's own row of it; None, null or ""
/// takes it away
pub fn new_people_default(
    _d: &Desk,
    _c: &Call<'_>,
    _key: &str,
    _value: Option<&Value>,
) -> Result<Done<()>, ActionError> {
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// Every setting's value for the person on a profile
pub fn merged(_d: &Desk, _c: &Call<'_>, _profile: ProfileId) -> Result<Merged, ActionError> {
    Ok(Merged::default())
}

/// The person's own settings
pub fn own(_d: &Desk, _c: &Call<'_>) -> Result<Merged, ActionError> {
    Ok(Merged::default())
}

#[cfg(test)]
#[path = "../tests/unit/settings.rs"]
mod tests;
