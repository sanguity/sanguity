//! FamilyMemberHistory: each an entry of `familyHistory`

use super::load::Hit;
use super::parse::Parse;
use crate::import::{Budget, Stop};

/// A relative and what the records say they had
pub(super) fn member<'s>(_p: &mut Parse<'s>, _hit: Hit<'s>, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
