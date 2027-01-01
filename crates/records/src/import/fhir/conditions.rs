//! Conditions, and allergies and intolerances: each an entry of `problems`

use super::load::Hit;
use super::parse::Parse;
use crate::import::{Budget, Stop};

/// A Condition
pub(super) fn condition<'s>(
    _p: &mut Parse<'s>,
    _hit: Hit<'s>,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}

/// An AllergyIntolerance
pub(super) fn allergy<'s>(_p: &mut Parse<'s>, _hit: Hit<'s>, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
