//! Medicines: requests and statements as `med` events, pharmacy fills as `rx` events, and what is said of those
//! left out or whose dose isn't read

use super::load::Hit;
use super::parse::Parse;
use crate::import::{Budget, Stop, Warning};

/// A MedicationRequest, MedicationStatement or MedicationOrder
pub(super) fn request<'s>(_p: &mut Parse<'s>, _hit: Hit<'s>, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}

/// A MedicationDispense
pub(super) fn dispense<'s>(_p: &mut Parse<'s>, _hit: Hit<'s>, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}

/// The notes on doses not read and on medicines left out for their dates
pub(super) fn said(_p: &mut Parse, _b: &mut Budget) -> Result<Vec<Warning>, Stop> {
    Ok(Vec::new())
}
