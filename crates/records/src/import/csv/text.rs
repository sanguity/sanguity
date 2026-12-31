//! A file's bytes as text, lines ending in a line feed. Not yet written.

use crate::import::{Budget, Open, Stop};

/// The whole file's text
pub fn read_text(_f: &dyn Open, _b: &mut Budget) -> Result<String, Stop> {
    Ok(String::new())
}

/// The text of what is read to recognise a file, without a character or a line the cut left in half
pub fn head_text(_f: &dyn Open, _b: &mut Budget) -> Result<String, Stop> {
    Ok(String::new())
}
