//! Immunizations: each an `immunization` event

use super::load::Hit;
use super::parse::Parse;
use crate::import::{Budget, Stop};

/// An Immunization
pub(super) fn immunization<'s>(
    _p: &mut Parse<'s>,
    _hit: Hit<'s>,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}
