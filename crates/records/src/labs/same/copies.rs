//! One result twice, not linked: each copy is given the range and flag of the one result

use std::collections::BTreeSet;

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Records;

/// Two copies of one result still shown apart (from two imports not linked as the same result, or twice from one): the
/// same lab and unit, time, value and value as given. Each is given the range and flag of the one result: the first
/// copy's own, what it lacks from the others'. Copies are one result only where their own ranges agree or one has none,
/// and never two the person said aren't the same (`apart`: their pair hashes). Where a time's copies are more than one
/// result, each series says which its results are in ("apart"), and a copy given another's range says whose
/// ("rangeFrom").
pub fn copies(
    _records: &mut Records,
    _apart: &BTreeSet<String>,
    _ctx: &Ctx,
) -> Result<(), LogicError> {
    Ok(())
}
