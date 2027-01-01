//! Encounters, appointments, procedures and imaging studies

use super::load::Hit;
use super::parse::Parse;
use crate::import::{Budget, Stop};

/// An Encounter: a visit, a hospital stay, or for a planned one an entry of `upcoming`
pub(super) fn encounter<'s>(
    _p: &mut Parse<'s>,
    _hit: Hit<'s>,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}

/// An Appointment that is booked or pending: an entry of `upcoming`
pub(super) fn appointment<'s>(
    _p: &mut Parse<'s>,
    _hit: Hit<'s>,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}

/// A Procedure: a `procedure` event
pub(super) fn procedure<'s>(
    _p: &mut Parse<'s>,
    _hit: Hit<'s>,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}

/// An ImagingStudy that no report here describes: an `imaging` event
pub(super) fn imaging<'s>(_p: &mut Parse<'s>, _hit: Hit<'s>, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
