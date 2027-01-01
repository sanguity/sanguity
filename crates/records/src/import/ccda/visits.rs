//! Visits

use super::{Out, Page};
use crate::import::{Budget, Stop};
use crate::read::xml::Element;

/// One visit, and a hospital stay for an admission, from an encompassingEncounter or an encounter entry
pub fn visit<'a>(
    _page: &Page<'a>,
    _encounter: Element<'a>,
    _out: &mut Out,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}

/// The document's visits into `out`
pub fn visits(_page: &Page, _out: &mut Out, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
