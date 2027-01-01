//! Vaccines

use super::{Out, Page};
use crate::import::{Budget, Stop};

/// The document's immunizations into `out`: those given, not the refused or the planned
pub fn immunizations(_page: &Page, _out: &mut Out, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
