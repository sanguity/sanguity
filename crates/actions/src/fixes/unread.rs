//! Corrections that can't be read

use pycompat::json::{Object, Value};
use records::base::identity::keys_of;
use records::fixes::apply::OF_MEDS;
use records::keys::marks::edit_target;
use store::rows::ProfileId;
use store::rows::records::{edits, events};
use store::tx::Read;

use super::{if_read, is_med, read_event, value_of};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::meds::list::readable;

/// Whether a correction may be of a medication's record where its value doesn't say: by its kind, and by the records
/// that are found by what it is kept under. One whose record isn't there, or is beside one that can't be read, may be
pub(super) fn may_be_of_a_med(
    d: &Desk,
    c: &Call<'_>,
    r: &Read<'_>,
    p: ProfileId,
    row: &edits::Row,
) -> Result<bool, ActionError> {
    if !OF_MEDS.contains(&row.action.as_str()) {
        return Ok(false);
    }
    let pepper = d.ctx(c).pepper;
    let other = (row.action == "merge").then(|| row.other.as_deref().unwrap_or_default());
    let (mut found, mut found_other) = (false, other.is_none());
    for event in events::of_profile(r, p)? {
        let event = if_read(readable(event).and_then(|event| read_event(r, &event.body)))?;
        let Some(event) = event else {
            return Ok(true);
        };
        for key in keys_of(&event) {
            let target = edit_target(pepper, &key);
            let (is, is_other) = (target == row.target, Some(target.as_str()) == other);
            if (is || is_other) && is_med(&event.kind) {
                return Ok(true);
            }
            found |= is;
            found_other |= is_other;
        }
    }
    Ok(!(found && found_other))
}

/// Of the profile's other corrections, those made at once with `row`, whose word for that is `batch`, each with its
/// value. All of one act are made at one time by one person: [`ActionError::Unreadable`] where one that can't be read
/// was made then, as it may be one of them
pub(crate) fn made_with(
    r: &Read<'_>,
    p: ProfileId,
    row: &edits::Row,
    batch: &Value,
) -> Result<Vec<(edits::Row, Object)>, ActionError> {
    let mut out = Vec::new();
    for other in edits::of_profile(r, p)? {
        let other = readable(other)?;
        if other.id == row.id {
            continue;
        }
        match if_read(value_of(r, other.value.as_ref()))? {
            Some(value) if value.get("batch") == Some(batch) => out.push((other, value)),
            Some(_) => {}
            None if (other.at, other.created_by) == (row.at, row.created_by) => {
                return Err(ActionError::Unreadable);
            }
            None => {}
        }
    }
    Ok(out)
}
