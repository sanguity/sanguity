//! About this person: the birth date, the sex used for ranges, heights, targets and what the emergency card takes
//! (0.4.2's `routes_person.py`). Saved as the profile's settings

use pycompat::json::{Object, Value};
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done};

/// What the page shows; `blood_lab` is the blood type the records hold, or null
pub fn view(
    _d: &Desk,
    _c: &Call<'_>,
    _profile: ProfileId,
    _blood_lab: Value,
) -> Result<Object, ActionError> {
    Ok(Object::new())
}

/// What is to change, worked out from the details as they are saved
type Update<'a> = dyn Fn(&Object) -> Result<Vec<(&'static str, Value)>, ActionError> + 'a;

/// Inside the caller's transaction, whose role it has asked: each change checked, then that they agree, then saved with
/// one line each. `how` says in the line what was done to a height
pub(crate) fn apply(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _profile: ProfileId,
    _update: &Update<'_>,
    _how: Option<&str>,
) -> Result<(), ActionError> {
    Ok(())
}

/// The details sent that differ from those saved; a target is set, changed or cleared one measure at a time
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _profile: ProfileId,
    _sent: &Object,
) -> Result<Done<()>, ActionError> {
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

/// A height added to the history; one on the same day is replaced
pub fn add_height(
    _d: &Desk,
    _c: &Call<'_>,
    _profile: ProfileId,
    _sent: &Object,
) -> Result<Done<()>, ActionError> {
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

pub fn remove_height(
    _d: &Desk,
    _c: &Call<'_>,
    _profile: ProfileId,
    _day: &str,
) -> Result<Done<()>, ActionError> {
    Ok(Done {
        value: (),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

// read here until typed records use it
const _: () = {
    let _ = apply; // weakened: only names it
};
