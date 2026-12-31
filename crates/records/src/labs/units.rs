//! What stands after a value's number. Not yet written.

use super::names::LabNames;

/// What was made of the text after a number; "" for none
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct After {
    pub unit: String,
    pub flag: String,
}

/// Whether a text has the shape of a unit
pub fn is_unit(_s: &str, _touching: bool) -> bool {
    false
}

pub fn same_unit(_a: &str, _b: &str, _test: &str, _names: &LabNames) -> bool {
    false
}

pub fn after_number(
    _rest: &str,
    _unit: &str,
    _touching: bool,
    _test: &str,
    _names: &LabNames,
) -> Option<After> {
    None
}
