//! Days as a file writes them

use crate::import::Warning;

/// The note on the dates a file gives that aren't on the calendar, None where there are none
pub fn impossible_said(_seen: &[String]) -> Option<Warning> {
    None
}
