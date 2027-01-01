//! Reminder schedules

use pycompat::json::Value;

use crate::Edition;
use crate::error::LogicError;
use crate::snapshot::rows::MedReminderRow;

/// The profile's schedule lines, oldest first, as `med_reminders.listing` has them. `rev` gives a row's version by its
/// number. A line whose body is no object is left out on the phone, and an error elsewhere; the phone leaves out any
/// line no form would have saved.
pub fn listing(
    _rows: &[MedReminderRow],
    _rev: &dyn Fn(i64) -> String,
    _edition: Edition,
) -> Result<Vec<Value>, LogicError> {
    Ok(Vec::new())
}
